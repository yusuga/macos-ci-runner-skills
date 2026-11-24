#!/usr/bin/env python3
"""CI-owned cache inventory/deletion. Service control remains with the operator.

Only stdout JSONL is emitted; the administrator captures it outside the cleanup
scope. This program never starts/stops a runner or submits a GitHub job.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import stat
import subprocess
import sys
import uuid

VERSION = 1
IDENTITY_KEYS = ('ci_user', 'ci_uid', 'ci_generated_uid', 'home', 'runner_root', 'runner_id', 'service_label')
CACHE_LEAVES = {'Build', 'Index.noindex', 'ModuleCache.noindex', 'CompilationCache.noindex',
                'SDKStatCaches.noindex', 'SDKExplicitPrecompiledModules'}
PROTECTED_NAMES = {'Logs', 'evidence', 'salvages', 'recoveries', 'TestResults', 'PackageResults',
                   '.git', '.runner', 'state.json', 'coverage', 'Coverage', 'Licenses', 'LICENSE'}
WARM_PROTECTED_NAMES = {name.casefold() for name in PROTECTED_NAMES} | {'state'}
BUSY_NAMES = {'Runner.Listener', 'Runner.Worker', 'xcodebuild', 'swift-frontend', 'swiftc',
              'swift-build', 'swift-package', 'clang', 'clang++', 'ld', 'java', 'gradle',
              'kotlinc', 'uv', 'pip', 'pip3', 'simctl', 'Simulator'}


class Refusal(Exception):
    pass


def utcnow():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def emit(value):
    print(json.dumps(value, ensure_ascii=False, allow_nan=False), flush=True)


def load(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise Refusal('duplicate_json_key')
            result[key] = value
        return result
    raw = sys.stdin.read() if path == '-' else Path(path).read_text()
    return json.loads(raw, object_pairs_hook=unique,
                      parse_constant=lambda value: (_ for _ in ()).throw(Refusal('nonfinite_json')))


def require(value, code):
    if not value:
        raise Refusal(code)


def normalized(value):
    require(isinstance(value, str) and value.startswith('/') and '\x00' not in value, 'invalid_path')
    p = Path(value)
    require(str(p) == value and '..' not in p.parts, 'noncanonical_path')
    return p


def inside(path, root):
    return path == root or root in path.parents


def fs_identity(path):
    s = path.lstat()
    return {'device': s.st_dev, 'inode': s.st_ino, 'uid': s.st_uid, 'mode': stat.S_IFMT(s.st_mode)}


def checked_path(path, home, uid, directory=True):
    require(inside(path, home), 'outside_ci_home')
    require(home.resolve() == home, 'symlink_home')
    identities = []
    for p in (path, *path.parents):
        if not inside(p, home):
            break
        s = p.lstat()
        require(not stat.S_ISLNK(s.st_mode), 'symlink_ancestor')
        require(s.st_uid == uid, 'wrong_owner')
        require(s.st_dev == home.stat().st_dev, 'different_mount')
        identities.append((s.st_dev, s.st_ino))
    if directory:
        require(path.is_dir(), 'not_directory')
    return identities


def disjoint_candidate(path, home, uid, protected_paths):
    chain = checked_path(path, home, uid)
    for other in protected_paths:
        require(not (inside(path, other) or inside(other, path)), 'overlaps_protected_path')
        other_chain = checked_path(other, home, uid, directory=False)
        # Only the endpoints may establish overlap. Siblings share ancestors.
        require(chain[0] not in other_chain and other_chain[0] not in chain, 'overlaps_protected_path')


def check_warm_spelling(path, warm_root):
    # On case-insensitive volumes, a requested "build" can refer to an actual
    # "Build" source directory. Classify names exactly as stored below the root.
    parent = warm_root
    for part in path.relative_to(warm_root).parts:
        with os.scandir(parent) as entries:
            require(any(entry.name == part for entry in entries), 'unapproved_cache_location')
        parent /= part


def target_identity(request):
    target = {key: request[key] for key in IDENTITY_KEYS}
    require(isinstance(target['ci_uid'], int) and not isinstance(target['ci_uid'], bool)
            and target['ci_uid'] > 0, 'invalid_uid')
    require(isinstance(target['runner_id'], int) and target['runner_id'] > 0, 'invalid_runner_id')
    require(re.fullmatch(r'[A-Za-z0-9_-]+', target['ci_user']) is not None, 'invalid_user')
    require(str(uuid.UUID(target['ci_generated_uid'])).lower() == target['ci_generated_uid'].lower(), 'invalid_generated_uid')
    require(isinstance(target['service_label'], str) and target['service_label'].startswith('actions.runner.')
            and re.fullmatch(r'[A-Za-z0-9_.-]+', target['service_label']), 'invalid_service_label')
    home, runner = normalized(target['home']), normalized(target['runner_root'])
    require(runner.parent == home / 'actions-runners', 'invalid_runner_root')
    return target


def verify_account(target):
    user = pwd.getpwnam(target['ci_user'])
    require(user.pw_uid == target['ci_uid'] and user.pw_dir == target['home'], 'account_mismatch')
    require(sys.platform == 'darwin', 'macos_required')
    groups = subprocess.run(['/usr/bin/id', '-Gn', target['ci_user']], capture_output=True,
                            text=True, check=False, timeout=15)
    require(groups.returncode == 0 and 'admin' not in groups.stdout.split(), 'standard_ci_account_required')
    result = subprocess.run(['/usr/bin/dscl', '/Search', '-read', '/Users/' + target['ci_user'], 'GeneratedUID'],
                            capture_output=True, text=True, check=False, timeout=15)
    require(result.returncode == 0, 'directory_service_unavailable')
    tokens = result.stdout.split()
    require(len(tokens) == 2 and tokens[0] == 'GeneratedUID:' and
            tokens[1].lower() == target['ci_generated_uid'].lower(), 'generated_uid_mismatch')
    checked_path(Path(target['runner_root']), Path(target['home']), target['ci_uid'])


def processes(uid):
    result = subprocess.run(['/bin/ps', '-axo', 'uid=,pid=,comm='], capture_output=True,
                            text=True, check=False, timeout=15)
    require(result.returncode == 0, 'process_observation_failed')
    found = []
    for line in result.stdout.splitlines():
        parts = line.strip().split(None, 2)
        require(len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit(), 'incomplete_process_observation')
        if int(parts[0]) == uid and int(parts[1]) != os.getpid():
            name = Path(parts[2]).name
            if name in BUSY_NAMES or name.startswith(('GradleDaemon', 'pytest', 'xctest')):
                found.append({'pid': int(parts[1]), 'name': name})
    return found


def disk(path):
    usage = shutil.disk_usage(path)
    return {'free_bytes': usage.free, 'total_bytes': usage.total}


def protected_name(path, warm=False):
    if warm and (path.name.casefold() in WARM_PROTECTED_NAMES or path.name.casefold().startswith('.credentials')):
        return True
    return (path.name in PROTECTED_NAMES or path.name.startswith('.credentials') or
            path.suffix.lower() in {'.log', '.ips', '.xcresult', '.xcarchive', '.profdata', '.profraw'} or
            'coverage' in path.name.lower())


def warm_state_root(request, home):
    if 'warm_state_namespace' not in request:
        return None
    name = request['warm_state_namespace']
    require(isinstance(name, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,254}', name)
            and not protected_name(Path(name), warm=True), 'invalid_warm_state_namespace')
    return home / '.local/state' / name / 'ci-warm-smoke-v1'


def tree(path, uid, protect=True, warm=False):
    """No symlink following, no mount crossing. Fingerprint covers all entries."""
    before = path.lstat()
    require(stat.S_ISDIR(before.st_mode) and not path.is_symlink(), 'invalid_candidate')
    logical = allocated = count = 0
    fingerprint = hashlib.sha256()
    protected = []
    stack = [path]
    while stack:
        current = stack.pop()
        s = current.lstat()
        require(s.st_uid == uid, 'descendant_wrong_owner')
        require(s.st_dev == before.st_dev, 'descendant_mount')
        rel = str(current.relative_to(path))
        fingerprint.update(json.dumps([rel, s.st_mode, s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns,
                                       s.st_ctime_ns, s.st_nlink], separators=(',', ':')).encode())
        if protect and protected_name(current, warm=warm):
            protected.append(str(current))
        allocated += s.st_blocks * 512
        if stat.S_ISDIR(s.st_mode):
            with os.scandir(current) as entries:
                stack.extend(sorted((Path(e.path) for e in entries), key=str, reverse=True))
        else:
            logical += s.st_size
            count += 1
    return {'logical_bytes': logical, 'allocated_bytes': allocated, 'files': count}, fingerprint.hexdigest(), protected


def record(path, uid):
    s = path.lstat()
    require(s.st_uid == uid and not stat.S_ISLNK(s.st_mode), 'invalid_protected_path')
    if path.is_file():
        h = hashlib.sha256()
        with path.open('rb') as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b''):
                h.update(chunk)
        return {'path': str(path), 'kind': 'file', 'size': s.st_size, 'sha256': h.hexdigest()}
    _, signature, _ = tree(path, uid, protect=False)
    return {'path': str(path), 'kind': 'directory', 'fingerprint': signature}


def retained_size(path, home, uid):
    """Measure retained roots without following symlinks or unreadable input."""
    try:
        p = normalized(path)
        require(inside(p, home), 'retained_outside_home')
        # An exists() lookup through an unsafe/missing ancestor cannot prove
        # absence. Check the parent before reporting a known zero remainder.
        checked_path(p.parent, home, uid)
        try:
            s = p.lstat()
        except FileNotFoundError:
            return dict(ZERO)
        require(not stat.S_ISLNK(s.st_mode) and s.st_uid == uid, 'unmeasurable_retained')
        if stat.S_ISDIR(s.st_mode):
            checked_path(p, home, uid)
            return tree(p, uid, protect=False)[0]
        return {'logical_bytes': s.st_size, 'allocated_bytes': s.st_blocks * 512, 'files': 1}
    except (OSError, Refusal, ValueError):
        return None


def retained_after(plan):
    return [{'path': row['path'], 'after': retained_size(row['path'], Path(plan['target']['home']), plan['target']['ci_uid'])}
            for row in plan.get('retained', [])]


def cache_policy(path, home, runner, warm_root):
    rel = path.relative_to(home).parts
    warm = warm_root is not None and inside(path, warm_root)
    scope_parts = path.relative_to(warm_root).parts if warm else rel
    if any(protected_name(Path(part), warm=warm) for part in scope_parts):
        return None
    direct = {('Library', 'Caches', 'pip'), ('.cache', 'pip'), ('.cache', 'uv'), ('Library', 'Caches', 'uv')}
    if rel in direct:
        return 'download-cache'
    if path.parent == home / 'Library/Caches/org.swift.swiftpm' and path.name in {'repositories', 'artifacts', 'manifests'}:
        return 'verified-download-cache'
    tools = home / '.cache/actions-tool-cache'
    if path.parent == tools:
        return 'verified-tool-cache'
    scopes = [home / 'Library/Developer/Xcode/DerivedData', runner / '_work/_temp']
    # Any checked-out repository .work-tmp is considered only below _work;
    # .git, tracked sources and arbitrary build paths are never roots.
    work = runner / '_work'
    in_work_tmp = inside(path, work) and '.work-tmp' in path.relative_to(work).parts
    if warm or any(inside(path, scope) for scope in scopes) or in_work_tmp:
        if path.name in {'clang-cache', 'swift-cache', 'swiftpm-build'} and inside(path, runner / '_work'):
            return 'build-cache'
        derived_parts = scope_parts if warm else path.parts
        if path.name in CACHE_LEAVES and ('DerivedData' in derived_parts or '.noindex' in path.name):
            return 'build-cache'
        if path.name in {'SourcePackages', 'venv', '.venv', 'source-snapshot', 'swiftpm-cache', '.build'}:
            return 'verified-regeneratable'
        if warm and path.name == 'build':
            return 'verified-regeneratable'
    if path == runner / '_work/_actions':
        return 'verified-actions-cache'
    return None


def discover_derived(root, home, runner, retained, warm_root):
    """Discover standard cache leaves; do not descend into snapshots/packages."""
    result = []
    stack = [root]
    while stack:
        p = stack.pop()
        if not p.exists():
            continue
        if p.is_symlink() or protected_name(p, warm=root == warm_root):
            retained.append({'path': str(p), 'reason': 'protected_or_symlink'})
            continue
        policy = cache_policy(p, home, runner, warm_root)
        if policy == 'build-cache':
            if inside(p, home / 'Library/Developer/Xcode/DerivedData'):
                result.append((p, policy, 'Xcode standard build/index output; rebuild using the recorded project inputs.'))
            else:
                # Job scratch can also hold source snapshots and test inputs
                # named DerivedData/Build. Names alone do not prove disposability.
                retained.append({'path': str(p), 'reason': 'job_cache_requires_regeneration_evidence'})
            continue
        if policy == 'verified-regeneratable':
            retained.append({'path': str(p), 'reason': 'input_or_source_cache_requires_explicit_retrieval_evidence'})
            continue
        if p.name in {'SourcePackages', 'checkouts', 'repositories', '.build', 'payload', 'restore', 'snapshot'}:
            retained.append({'path': str(p), 'reason': 'input_or_source_cache_requires_explicit_retrieval_evidence'})
            continue
        if p.is_dir():
            try:
                with os.scandir(p) as entries:
                    stack.extend(Path(e.path) for e in entries if e.is_dir(follow_symlinks=False))
            except OSError:
                retained.append({'path': str(p), 'reason': 'unreadable'})
    return result


def simulator_inventory(request):
    env = os.environ.copy()
    if request.get('developer_dir'):
        developer = normalized(request['developer_dir'])
        require(str(developer).startswith('/Applications/') and developer.is_dir(), 'invalid_developer_dir')
        env['DEVELOPER_DIR'] = str(developer)
    result = subprocess.run(['/usr/bin/xcrun', 'simctl', 'list', 'devices', '--json'], env=env,
                            capture_output=True, text=True, check=False, timeout=30)
    require(result.returncode == 0, 'simulator_observation_failed')
    raw = json.loads(result.stdout)
    found = {}
    for runtime, devices in raw['devices'].items():
        for device in devices:
            require(device['udid'] not in found, 'duplicate_simulator_identity')
            found[device['udid']] = dict(device, runtime=runtime)
    return found, env


def make_plan(request):
    target = target_identity(request)
    verify_account(target)
    home, runner, uid = Path(target['home']), Path(target['runner_root']), target['ci_uid']
    retained, candidates, protected = [], [], []
    protected_paths = [normalized(p) for p in request.get('protected_paths', [])]
    for p in protected_paths:
        require(inside(p, home), 'protected_path_outside_home')
        # File paths need the same ancestor/owner checks as candidate dirs.
        checked_path(p if p.is_dir() else p.parent, home, uid)
        protected.append(record(p, uid))
    roots = [home / 'Library/Developer/Xcode/DerivedData', runner / '_work/_temp']
    warm_root = warm_state_root(request, home)
    if warm_root is not None:
        roots.append(warm_root)
    # Locate .work-tmp only in the conventional two-level checkout layout.
    work = runner / '_work'
    if work.exists():
        for a in work.iterdir():
            if a.is_dir() and not a.is_symlink() and not a.name.startswith('_'):
                for b in a.iterdir():
                    if b.is_dir() and not b.is_symlink() and (b / '.work-tmp').is_dir():
                        roots.append(b / '.work-tmp')
    raw = []
    for root in roots:
        if root.exists():
            checked_path(root, home, uid)
            raw.extend(discover_derived(root, home, runner, retained, warm_root))
    for suffix in ['Library/Caches/pip', '.cache/pip', '.cache/uv', 'Library/Caches/uv']:
        p = home / suffix
        if p.exists():
            raw.append((p, 'download-cache', 'Package-manager download/build cache; package installs are preserved.'))
    for item in request.get('verified_regeneratable_paths', []):
        p = normalized(item['path'])
        policy = cache_policy(p, home, runner, warm_root)
        require(policy is not None, 'unapproved_cache_location')
        require(isinstance(item.get('reason'), str) and item['reason'].strip() and
                isinstance(item.get('rebuild_command'), str) and item['rebuild_command'].strip(), 'missing_retrieval_evidence')
        if p.exists():
            raw.append((p, policy, item['reason'] + ' Rebuild: ' + item['rebuild_command']))
    retrieval_roots = [home / 'Library/Caches/org.swift.swiftpm' / leaf
                       for leaf in ['repositories', 'artifacts', 'manifests']]
    retrieval_roots.append(runner / '_work/_actions')
    tools_root = home / '.cache/actions-tool-cache'
    if tools_root.is_dir() and not tools_root.is_symlink():
        retrieval_roots.extend(tools_root.iterdir())
    for p in retrieval_roots:
        if p.exists() and not any(p == item[0] for item in raw):
            retained.append({'path': str(p), 'reason': 'cache_requires_explicit_retrieval_evidence'})
    requested_simulators = request.get('simulators', [])
    available = simulator_inventory(request)[0] if requested_simulators else {}
    for item in requested_simulators:
        udid = item['udid']
        require(str(uuid.UUID(udid)).lower() == udid.lower() and item.get('disposable') is True
                and isinstance(item.get('regeneration_evidence'), str) and item['regeneration_evidence'].strip(), 'unverified_simulator')
        actual = available.get(udid)
        if actual is None:
            retained.append({'path': udid, 'reason': 'simulator_not_present'})
            continue
        require(actual['name'] == item['name'] and actual['runtime'] == item['runtime'], 'simulator_identity_mismatch')
        raw.append((home / 'Library/Developer/CoreSimulator/Devices' / udid,
                    'simulator', item['regeneration_evidence']))
    devices_root = home / 'Library/Developer/CoreSimulator/Devices'
    if devices_root.is_dir() and not devices_root.is_symlink():
        for p in devices_root.iterdir():
            if p.is_dir() and not any(p == item[0] for item in raw):
                retained.append({'path': str(p), 'reason': 'simulator_requires_regeneration_and_ownership_evidence'})
    chosen = []
    for p, category, reason in sorted(raw, key=lambda row: (len(row[0].parts), str(row[0]))):
        if any(inside(p, old) for old in chosen):
            continue
        chosen.append(p)
        try:
            disjoint_candidate(p, home, uid, protected_paths)
            if warm_root is not None and inside(p, warm_root):
                check_warm_spelling(p, warm_root)
            size, fingerprint, evidence = tree(p, uid, protect=category != 'simulator',
                                               warm=warm_root is not None and inside(p, warm_root))
            require(not evidence, 'contains_evidence')
            row = {'path': str(p), 'category': category, 'reason': reason, 'before': size,
                   'identity': fs_identity(p), 'fingerprint': fingerprint}
            if category == 'simulator':
                row['simulator'] = next(x for x in requested_simulators if x['udid'] == p.name)
            candidates.append(row)
        except (OSError, Refusal) as error:
            retained.append({'path': str(p), 'reason': str(error) if isinstance(error, Refusal) else type(error).__name__})
    retained = [item for item in retained if not any(inside(Path(item['path']), Path(c['path'])) for c in candidates)]
    retained = [dict(path=p, reason=r) for p, r in sorted({(item['path'], item['reason']) for item in retained})]
    for row in retained:
        p = Path(row['path'])
        row['category'] = (cache_policy(p, home, runner, warm_root) if inside(p, home) else None) or 'protected-or-unclassified'
        row['before'] = retained_size(row['path'], home, uid)
    scope_complete = not any(item['reason'] not in {'protected_or_symlink', 'simulator_not_present'} for item in retained)
    return {'version': VERSION, 'target': target, 'created_at': utcnow(), 'candidates': candidates,
            'retained': retained, 'protected': protected, 'request': request,
            'scope_complete': scope_complete,
            'disk_before': disk(home), 'observed_busy_processes': processes(uid)}


def check_receipt(plan, receipt):
    require(os.geteuid() != 0 and os.geteuid() == plan['target']['ci_uid'], 'clean_requires_ci_uid_not_root')
    require(receipt.get('target') == plan['target'], 'receipt_identity_mismatch')
    require(receipt.get('maintenance_window_confirmed') is True, 'maintenance_window_not_confirmed')
    state = receipt.get('runner_state', {})
    require((state.get('before') == 'online' and state.get('stopped_by_this_invocation') is True
             and state.get('restore') == 'pending') or
            (state.get('before') == 'stopped' and state.get('stopped_by_this_invocation') is False
             and state.get('restore') == 'not_needed'), 'invalid_runner_state')
    remote, local = receipt['remote'], receipt['local']
    require(remote.get('complete') is True and type(remote.get('active_runs')) is int and remote['active_runs'] == 0
            and type(remote.get('queued_runs')) is int and remote['queued_runs'] == 0, 'remote_not_idle')
    require(all(local.get(k) is True for k in ['listener_stopped', 'worker_absent', 'shared_users_absent',
                                             'other_runners_absent', 'observation_complete']), 'local_not_quiescent')
    now = dt.datetime.now(dt.timezone.utc)
    for observation in [remote, local]:
        stamp = dt.datetime.fromisoformat(observation['checked_at'].replace('Z', '+00:00'))
        require(stamp.tzinfo is not None and 0 <= (now - stamp).total_seconds() <= 120, 'stale_observation')
    require(not processes(plan['target']['ci_uid']), 'busy_process')


def check_protected(plan):
    changed = []
    for old in plan['protected']:
        try:
            if record(Path(old['path']), plan['target']['ci_uid']) != old:
                changed.append(old['path'])
        except (OSError, Refusal):
            changed.append(old['path'])
    return {'unchanged': not changed, 'changed': changed}


ZERO = {'logical_bytes': 0, 'allocated_bytes': 0, 'files': 0}


def stat_key(s):
    return [s.st_mode, s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns, s.st_nlink]


def same_inode(s, expected):
    return s.st_dev == expected.st_dev and s.st_ino == expected.st_ino and s.st_mode == expected.st_mode


def bound_delete(path, home, uid, expected, started):
    """Bind every deletion to open directory descriptors, never re-resolve path.

    Directory links are checked through their already-open parents before each
    operation. New children are not added to the snapshot/deletion set.
    """
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    descriptors, chain = [], []
    root_fd = os.open('/', flags)
    descriptors.append(root_fd)

    def verify_chain():
        for parent_fd, name, original in chain:
            current = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
            require(same_inode(current, original), 'target_changed')

    def snapshot(fd, relative, accumulator):
        s = os.fstat(fd)
        require(s.st_uid == uid and s.st_dev == home.stat().st_dev, 'bound_owner_or_mount_changed')
        accumulator.append((relative, s))
        children = {}
        for name in sorted(os.listdir(fd)):
            child = os.stat(name, dir_fd=fd, follow_symlinks=False)
            require(child.st_uid == uid and child.st_dev == s.st_dev, 'bound_owner_or_mount_changed')
            rel = name if relative == '.' else relative + '/' + name
            if stat.S_ISDIR(child.st_mode):
                child_fd = os.open(name, flags, dir_fd=fd)
                try:
                    require(same_inode(os.fstat(child_fd), child), 'target_changed')
                    children[name] = snapshot(child_fd, rel, accumulator)
                finally:
                    os.close(child_fd)
            else:
                accumulator.append((rel, child))
                children[name] = {'stat': child}
        return {'stat': s, 'children': children}

    def remove_contents(fd, node):
        verify_chain()
        require(stat_key(os.fstat(fd)) == stat_key(node['stat']), 'target_changed')
        require(set(os.listdir(fd)) == set(node['children']), 'target_changed')
        for name, child in node['children'].items():
            verify_chain()
            actual = os.stat(name, dir_fd=fd, follow_symlinks=False)
            require(stat_key(actual) == stat_key(child['stat']), 'target_changed')
            if 'children' in child:
                child_fd = os.open(name, flags, dir_fd=fd)
                try:
                    require(stat_key(os.fstat(child_fd)) == stat_key(child['stat']), 'target_changed')
                    chain.append((fd, name, child['stat']))
                    try:
                        remove_contents(child_fd, child)
                        verify_chain()
                        os.rmdir(name, dir_fd=fd)
                    finally:
                        chain.pop()
                finally:
                    os.close(child_fd)
            else:
                # unlink never follows a leaf symlink. No recursive deletion of
                # a replacement directory can occur through this operation.
                os.unlink(name, dir_fd=fd)

    try:
        parent_fd = root_fd
        current = Path('/')
        for name in path.parts[1:]:
            original = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
            require(stat.S_ISDIR(original.st_mode), 'symlink_or_nondirectory_ancestor')
            fd = os.open(name, flags, dir_fd=parent_fd)
            descriptors.append(fd)
            require(same_inode(os.fstat(fd), original), 'target_changed')
            chain.append((parent_fd, name, original))
            current /= name
            if inside(current, home):
                require(original.st_uid == uid and original.st_dev == home.stat().st_dev, 'wrong_owner_or_mount')
            parent_fd = fd
        require(fs_identity(path) == expected['identity'], 'target_changed')
        rows = []
        node = snapshot(fd, '.', rows)
        h = hashlib.sha256()
        for rel, s in rows:
            h.update(json.dumps([rel, s.st_mode, s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns,
                                 s.st_ctime_ns, s.st_nlink], separators=(',', ':')).encode())
        require(h.hexdigest() == expected['fingerprint'], 'target_changed')
        started()
        verify_chain()
        remove_contents(fd, node)
        verify_chain()
        os.rmdir(path.name, dir_fd=chain[-1][0])
    finally:
        for fd in reversed(descriptors):
            os.close(fd)


def execute(plan, receipt, output=emit):
    report_plan = dict(plan, disk_before=disk(plan['target']['home']))
    output({'event': 'begin', 'mode': 'clean', 'plan': report_plan, 'runner_state': receipt.get('runner_state', {})})
    overall = 'blocked'
    error_code = None
    try:
        require(plan['version'] == VERSION and plan['target'] == target_identity(plan['request']), 'invalid_plan')
        verify_account(plan['target'])
        check_receipt(plan, receipt)
        require(check_protected(plan)['unchanged'], 'protected_changed_before_clean')
        # Recompute the canonical policy from the original request. A manifest
        # cannot grant deletion of arbitrary paths just by changing candidates.
        fresh = make_plan(plan['request'])
        require(fresh['candidates'] == plan['candidates'] and fresh['protected'] == plan['protected']
                and fresh['retained'] == plan['retained']
                and fresh['scope_complete'] == plan.get('scope_complete'), 'plan_changed')
        home, uid = Path(plan['target']['home']), plan['target']['ci_uid']
        warm_root = warm_state_root(plan['request'], home)
        protected_paths = [Path(record['path']) for record in fresh['protected']]
        overall = 'success' if plan.get('scope_complete') is True else 'partial'
        for candidate in plan['candidates']:
            p = Path(candidate['path'])
            after = None
            status = 'failed'
            row_error = None
            try:
                require(not processes(plan['target']['ci_uid']), 'busy_process')
                disjoint_candidate(p, home, uid, protected_paths)
                size, signature, evidence = tree(p, plan['target']['ci_uid'], protect=candidate['category'] != 'simulator',
                                                 warm=warm_root is not None and inside(p, warm_root))
                require(fs_identity(p) == candidate['identity'] and signature == candidate['fingerprint']
                        and size == candidate['before'] and not evidence, 'target_changed')

                def start_entry():
                    output({'event': 'entry_started', 'path': str(p), 'before': candidate['before']})
                    disjoint_candidate(p, home, uid, protected_paths)
                    if warm_root is not None and inside(p, warm_root):
                        check_warm_spelling(p, warm_root)

                if candidate['category'] == 'simulator':
                    start_entry()
                    available, env = simulator_inventory(plan['request'])
                    item = candidate['simulator']
                    actual = available.get(item['udid'])
                    require(actual is not None and actual['name'] == item['name']
                            and actual['runtime'] == item['runtime'], 'simulator_changed')
                    for command in ['shutdown', 'delete']:
                        if command == 'shutdown' and actual.get('state') == 'Shutdown':
                            continue
                        result = subprocess.run(['/usr/bin/xcrun', 'simctl', command, item['udid']], env=env,
                                                capture_output=True, text=True, check=False, timeout=60)
                        require(result.returncode == 0, 'simulator_' + command + '_failed')
                    require(item['udid'] not in simulator_inventory(plan['request'])[0], 'simulator_still_registered')
                else:
                    bound_delete(p, home, uid, candidate, start_entry)
                require(not p.exists() and not p.is_symlink(), 'target_remains')
                after, status = dict(ZERO), 'deleted'
            except (OSError, Refusal, subprocess.SubprocessError, ValueError) as error:
                row_error = str(error) if isinstance(error, Refusal) else type(error).__name__
                status = 'skipped' if isinstance(error, Refusal) else 'failed'
                try:
                    after = tree(p, plan['target']['ci_uid'], protect=False)[0] if p.exists() else dict(ZERO)
                except (OSError, Refusal):
                    after = None
                overall = 'partial'
            output({'event': 'entry', 'path': str(p), 'status': status, 'before': candidate['before'],
                    'after': after, 'error': row_error})
            if row_error in {'busy_process', 'target_changed', 'wrong_owner', 'symlink_ancestor'}:
                break
    except (OSError, Refusal, KeyError, ValueError, subprocess.SubprocessError) as error:
        error_code = str(error) if isinstance(error, Refusal) else type(error).__name__
    except KeyboardInterrupt:
        overall, error_code = 'partial', 'interrupted'
    finally:
        try:
            protected = check_protected(plan)
        except (OSError, Refusal, KeyError, ValueError):
            protected = {'unchanged': False, 'changed': ['protected_observation_failed']}
        if not protected['unchanged']:
            overall = 'partial'
        try:
            after_disk = disk(plan['target']['home'])
        except OSError:
            after_disk = None
        output({'event': 'finish', 'status': overall, 'error': error_code, 'disk_after': after_disk,
                'protected_check': protected, 'retained_after': retained_after(plan),
                'runner_state': receipt.get('runner_state', {}), 'finished_at': utcnow()})
    return 0 if overall == 'success' else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    preview = commands.add_parser('preview')
    preview.add_argument('--request', required=True, help='JSON file or - for stdin')
    clean = commands.add_parser('clean')
    clean.add_argument('--bundle', required=True, help='{plan, receipt} JSON file or - for stdin')
    args = parser.parse_args()
    try:
        if args.command == 'preview':
            plan = make_plan(load(args.request))
            emit({'event': 'begin', 'mode': 'preview', 'plan': plan})
            for candidate in plan['candidates']:
                emit({'event': 'entry', 'path': candidate['path'], 'status': 'would_delete',
                      'before': candidate['before'], 'after': candidate['before']})
            emit({'event': 'finish', 'status': 'success', 'disk_after': disk(plan['target']['home']),
                  'protected_check': check_protected(plan), 'retained_after': retained_after(plan),
                  'runner_state': {'restore': 'not_applicable'}, 'finished_at': utcnow()})
            return 0
        bundle = load(args.bundle)
        return execute(bundle['plan'], bundle['receipt'])
    except (OSError, Refusal, KeyError, ValueError, subprocess.SubprocessError) as error:
        emit({'event': 'fatal', 'error': str(error) if isinstance(error, Refusal) else type(error).__name__})
        return 2


if __name__ == '__main__':
    sys.exit(main())
