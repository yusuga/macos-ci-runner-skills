#!/usr/bin/env python3
"""Read-only, fail-closed macOS runner/ACL checks. Python 3.9+, standard library."""
import argparse
import contextlib
import errno
import json
import os
import plistlib
import pwd
import re
import stat
import subprocess
import sys
import uuid
from urllib.parse import urlsplit

MAX_BYTES = 1024 * 1024
PERMISSIONS = frozenset('delete readattr writeattr readextattr writeextattr readsecurity writesecurity chown list search add_file add_subdirectory delete_child read write append execute'.split())
FLAGS = frozenset('file_inherit directory_inherit limit_inherit only_inherit'.split())
UUID_RE = re.compile(r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$')


class CheckError(Exception):
    def __init__(self, code, status=2, native_exit=None):
        self.code, self.status, self.native_exit = code, status, native_exit


def require(condition, code, status=2):
    if not condition:
        raise CheckError(code, status)


def integer(value, code='invalid_integer'):
    require(type(value) is int and value >= 0, code)
    return value


def string(value, code='invalid_string'):
    require(isinstance(value, str) and bool(value) and not any(c in value for c in '\x00\n\r'), code)
    return value


def absolute(value):
    string(value, 'invalid_path')
    require(value.startswith('/') and value == os.path.normpath(value) and not value.startswith('//'), 'invalid_path')
    return value


def canonical_uuid(value):
    require(isinstance(value, str) and UUID_RE.fullmatch(value), 'invalid_uuid')
    return str(uuid.UUID(value)).upper()


def fingerprint(st):
    kind = 'directory' if stat.S_ISDIR(st.st_mode) else 'file' if stat.S_ISREG(st.st_mode) else 'other'
    return dict(owner=st.st_uid, device=st.st_dev, inode=st.st_ino, type=kind)


def identity(st):
    return (st.st_dev, st.st_ino, st.st_uid, st.st_mode)


class CheckedPath:
    """Open every component relative to pinned directory FDs, never follow links."""
    def __init__(self, path, kind=None):
        self.path, self.kind, self.nodes = absolute(path), kind, []

    def __enter__(self):
        try:
            fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            self.nodes.append((None, '/', fd, os.fstat(fd)))
            parts = self.path.split('/')[1:] if self.path != '/' else []
            for index, name in enumerate(parts):
                parent = self.nodes[-1][2]
                flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                if index < len(parts) - 1 or self.kind == 'directory':
                    flags |= os.O_DIRECTORY
                fd = os.open(name, flags, dir_fd=parent)
                self.nodes.append((parent, name, fd, os.fstat(fd)))
            self.fd, self.st = self.nodes[-1][2:]
            require(fingerprint(self.st)['type'] in ('file', 'directory'), 'unsupported_file_type')
            require(self.kind is None or fingerprint(self.st)['type'] == self.kind, 'wrong_file_type', 1)
            self.verify()
            return self
        except FileNotFoundError:
            self.close()
            raise CheckError('missing_path', 1)
        except OSError as error:
            self.close()
            if error.errno in (errno.ELOOP, errno.ENOTDIR):
                raise CheckError('symlink_or_nondirectory', 1)
            raise
        except BaseException:
            self.close()
            raise

    def verify(self, stable=False):
        for parent, name, fd, original in self.nodes:
            now = os.stat(name if parent is not None else '/', dir_fd=parent, follow_symlinks=False)
            current_fd = os.fstat(fd)
            require(identity(now) == identity(original) == identity(current_fd), 'path_identity_changed', 1)
            if stable:
                require(now.st_ctime_ns == original.st_ctime_ns == current_fd.st_ctime_ns, 'path_metadata_changed', 1)
        require(not stat.S_ISLNK(now.st_mode), 'symlink_path', 1)

    def read(self):
        self.verify()
        require(stat.S_ISREG(self.st.st_mode), 'not_regular_file')
        require(self.st.st_size <= MAX_BYTES, 'file_too_large')
        chunks, count = [], 0
        while True:
            chunk = os.read(self.fd, min(65536, MAX_BYTES + 1 - count))
            if not chunk:
                break
            chunks.append(chunk)
            count += len(chunk)
            require(count <= MAX_BYTES, 'file_too_large')
        now = os.fstat(self.fd)
        require((now.st_size, now.st_mtime_ns, now.st_ctime_ns) == (self.st.st_size, self.st.st_mtime_ns, self.st.st_ctime_ns), 'file_changed', 1)
        self.verify()
        return b''.join(chunks)

    def close(self):
        for _, _, fd, _ in reversed(self.nodes):
            os.close(fd)
        self.nodes = []

    def __exit__(self, *unused):
        self.close()


def load(path, format='json'):
    with CheckedPath(path, 'file') as checked:
        data = checked.read()
    try:
        result = plistlib.loads(data) if format == 'plist' else json.loads(data.decode('utf-8-sig'))
    except (ValueError, UnicodeError, plistlib.InvalidFileException, OverflowError):
        raise CheckError('invalid_' + format)
    require(isinstance(result, dict), 'expected_object')
    return result


def native(args, pass_fds=()):
    require(args and args[0].startswith('/'), 'native_path_required')
    try:
        result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=10, check=False, env={'LC_ALL': 'C', 'LANG': 'C'}, pass_fds=pass_fds)
    except subprocess.TimeoutExpired:
        raise CheckError('native_timeout')
    except OSError:
        raise CheckError('native_unavailable')
    if result.returncode != 0:
        raise CheckError('native_failed', native_exit=result.returncode)
    require(len(result.stdout) <= MAX_BYTES, 'native_output_too_large')
    return result.stdout


class Resolver:
    def command(self, *args):
        try:
            return native(['/usr/bin/dsmemberutil'] + list(args)).decode('utf-8').strip()
        except UnicodeError:
            raise CheckError('principal_output_invalid')

    def get_uuid(self, option, value):
        return canonical_uuid(self.command('getuuid', option, value))

    def resolve(self, principal):
        string(principal, 'invalid_principal')
        match = re.fullmatch(r'(user|group):(.+)', principal)
        if match:
            kind, name = match.groups()
            value = canonical_uuid(name) if UUID_RE.fullmatch(name) else self.get_uuid('-U' if kind == 'user' else '-G', name)
        else:
            require(UUID_RE.fullmatch(principal), 'unknown_principal')
            kind, value = None, canonical_uuid(principal)
        result = self.command('getid', '-X', value)
        match = re.fullmatch(r'(uid|gid):\s*([0-9]+)', result)
        require(match is not None, 'principal_kind_unknown')
        actual = 'user' if match[1] == 'uid' else 'group'
        require(kind is None or kind == actual, 'principal_kind_mismatch')
        roundtrip = self.get_uuid('-u' if actual == 'user' else '-g', match[2])
        require(roundtrip == value, 'principal_roundtrip_mismatch')
        return actual + ':' + value


def parse_ace(raw, resolver):
    string(raw, 'invalid_ace')
    match = re.fullmatch(r'(.+?)\s+(?:(inherited)\s+)?(allow|deny)\s+([a-z_,]+)', raw)
    require(match is not None, 'unknown_ace_grammar')
    subject, inherited, effect, rights = match.groups()
    tokens = rights.split(',')
    require(len(set(tokens)) == len(tokens) and all(t in PERMISSIONS | FLAGS for t in tokens), 'unknown_ace_token')
    require(any(t in PERMISSIONS for t in tokens), 'missing_permissions')
    return dict(subject=resolver.resolve(subject), inherited=bool(inherited), effect=effect,
                permissions=sorted(set(tokens) & PERMISSIONS), flags=sorted(set(tokens) & FLAGS))


def parse_acl(output, resolver):
    try:
        lines = output.decode('utf-8').splitlines()
    except UnicodeError:
        raise CheckError('acl_encoding')
    require(bool(lines), 'acl_output_empty')
    require(re.match(r'^[d-][rwxStTs-]{9}[+@]?\s', lines[0]) is not None, 'unknown_acl_header')
    raw = []
    for line in lines[1:]:
        match = re.fullmatch(r'\s*([0-9]+):\s+(.+)', line)
        require(match is not None and int(match[1]) == len(raw), 'unknown_acl_output')
        raw.append(match[2])
    return raw, [parse_ace(ace, resolver) for ace in raw]


def acl_snapshot(path, resolver=None):
    resolver = resolver or Resolver()
    with CheckedPath(path) as checked:
        # macOS ls does not retrieve the real ACL through /dev/fd. Pin the
        # ancestry and detect replacement/restoration via inode and ctime.
        checked.verify(stable=True)
        output = native(['/bin/ls', '-lde', checked.path])
        checked.verify(stable=True)
        raw, canonical = parse_acl(output, resolver)
        checked.verify(stable=True)
        return dict(path=checked.path, **fingerprint(checked.st), raw=raw, canonical=canonical)


def validate_snapshot(snapshot, resolver):
    absolute(snapshot.get('path'))
    for key in ('device', 'inode', 'owner'):
        integer(snapshot.get(key))
    require(snapshot.get('type') in ('file', 'directory'), 'snapshot_type')
    raw, canonical = snapshot.get('raw'), snapshot.get('canonical')
    require(isinstance(raw, list) and isinstance(canonical, list), 'snapshot_ace_array')
    reparsed = [parse_ace(ace, resolver) for ace in raw]
    require(reparsed == canonical, 'snapshot_canonical_mismatch', 1)
    return reparsed


def acl_plan(baseline, current, subject, resolver=None):
    resolver = resolver or Resolver()
    require(re.fullmatch(r'user:[0-9a-fA-F-]{36}', subject) is not None, 'subject_requires_user_uuid')
    subject = resolver.resolve('user:' + canonical_uuid(subject[5:]))
    before, now = validate_snapshot(baseline, resolver), validate_snapshot(current, resolver)
    require(all(baseline[k] == current[k] for k in ('path', 'device', 'inode', 'owner', 'type')), 'acl_identity_mismatch', 1)
    require(before == now, 'acl_array_changed', 1)
    indexes = [i for i, ace in enumerate(now) if ace['subject'] == subject]
    require(len(indexes) == 1, 'subject_not_unique', 1)
    index = indexes[0]
    return dict(path=current['path'], index=index, subject=subject, expected_after=now[:index] + now[index + 1:],
                authorization='requires_separate_construction_record')


def parent_check(path, uid, device, inode):
    integer(uid); integer(device); integer(inode)
    with CheckedPath(path, 'directory') as checked:
        facts = dict(path=path, **fingerprint(checked.st))
        require((checked.st.st_uid, checked.st.st_dev, checked.st.st_ino) == (uid, device, inode), 'parent_identity_mismatch', 1)
        empty = not os.listdir(checked.fd)
        checked.verify()
        return dict(**facts, empty=empty, action='eligible_for_separate_rmdir' if empty else 'retain'), 0 if empty else 1


def account_identity(name):
    require(re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.-]*', name) is not None, 'invalid_account_name')
    try:
        entry = pwd.getpwnam(name)
    except KeyError:
        raise CheckError('missing_account', 1)
    output = native(['/usr/bin/dscl', '-plist', '.', '-read', '/Users/' + name,
                     'GeneratedUID', 'UniqueID', 'NFSHomeDirectory'])
    try:
        values = plistlib.loads(output)
        found = {key: values['dsAttrTypeStandard:' + key] for key in ('GeneratedUID', 'UniqueID', 'NFSHomeDirectory')}
        require(all(isinstance(v, list) and len(v) == 1 and isinstance(v[0], str) for v in found.values()), 'account_attributes')
        ds_uid = int(found['UniqueID'][0])
        require(ds_uid == entry.pw_uid and found['NFSHomeDirectory'][0] == entry.pw_dir, 'account_sources_disagree', 1)
        return dict(name=name, uid=entry.pw_uid, uuid=canonical_uuid(found['GeneratedUID'][0]), home=entry.pw_dir)
    except (ValueError, KeyError, TypeError, plistlib.InvalidFileException):
        raise CheckError('account_attributes')


def repository(value):
    string(value, 'invalid_repository')
    parts = urlsplit(value)
    require(parts.scheme == 'https' and parts.hostname and not parts.username and not parts.password
            and not parts.query and not parts.fragment and re.fullmatch(r'/[^/\s]+/[^/\s]+/?', parts.path), 'invalid_repository')
    require(parts.netloc == parts.hostname, 'invalid_repository')
    return value.rstrip('/')


def runner_check(manifest):
    require(manifest.get('scope', 'runner') in ('runner', 'account'), 'invalid_scope')
    account, expected, service = manifest.get('account'), manifest.get('runner'), manifest.get('service')
    require(all(isinstance(x, dict) for x in (account, expected, service)), 'manifest_objects')
    name, uid = string(account.get('name')), integer(account.get('uid'))
    account_uuid, home = canonical_uuid(account.get('uuid')), absolute(account.get('home'))
    root, plist = absolute(expected.get('root')), absolute(service.get('plist'))
    require(root != '/' and home != '/' and plist != '/', 'unsafe_root_path')
    agent_id, agent_name, repo = integer(expected.get('id')), string(expected.get('name')), repository(expected.get('repository'))
    label, program, working = string(service.get('label')), absolute(service.get('program')), absolute(service.get('working_directory'))
    expected_account = dict(name=name, uid=uid, uuid=account_uuid, home=home)
    require(account_identity(name) == expected_account, 'account_identity_mismatch', 1)
    snapshots = manifest.get('snapshots', {})
    require(isinstance(snapshots, dict), 'invalid_snapshots')
    facts, absent, retained = {}, [], []
    with contextlib.ExitStack() as stack:
        for key, path, kind in (('home', home, 'directory'), ('root', root, 'directory'), ('plist', plist, 'file')):
            try:
                checked = stack.enter_context(CheckedPath(path, kind))
            except CheckError as error:
                if error.code == 'missing_path':
                    absent.append(key)
                    facts[key] = dict(path=path, state='not_applicable_missing')
                    continue
                raise
            retained.append(checked)
            require(checked.st.st_uid == uid, key + '_owner_mismatch', 1)
            facts[key] = dict(path=path, state='present', **fingerprint(checked.st))
            if key in snapshots:
                require(isinstance(snapshots[key], dict), 'invalid_snapshot')
                for field in ('device', 'inode'):
                    require(integer(snapshots[key].get(field)) == facts[key][field], key + '_identity_mismatch', 1)
            if key == 'root':
                registry_file = stack.enter_context(CheckedPath(root + '/.runner', 'file'))
                retained.append(registry_file)
                require(registry_file.st.st_uid == uid, 'registry_owner_mismatch', 1)
                try:
                    registry = json.loads(registry_file.read().decode('utf-8-sig'))
                except (ValueError, UnicodeError):
                    raise CheckError('invalid_json')
                require(isinstance(registry, dict), 'expected_object')
                require(type(registry.get('agentId')) is int and isinstance(registry.get('agentName'), str) and isinstance(registry.get('gitHubUrl'), str), 'runner_fields')
                require((registry['agentId'], registry['agentName'], repository(registry['gitHubUrl'])) == (agent_id, agent_name, repo), 'runner_identity_mismatch', 1)
            elif key == 'plist':
                try:
                    data = plistlib.loads(checked.read())
                except (ValueError, plistlib.InvalidFileException, OverflowError):
                    raise CheckError('invalid_plist')
                require(isinstance(data, dict), 'plist_object')
                args = data.get('ProgramArguments')
                if args is not None:
                    require(isinstance(args, list) and bool(args) and all(isinstance(v, str) for v in args), 'plist_arguments')
                executable = data.get('Program', args[0] if args else None)
                require(data.get('Label') == label and executable == program and data.get('WorkingDirectory') == working, 'service_identity_mismatch', 1)
        other_runners, other_agents, survey_unknown = [], [], []
        approved = manifest.get('approved_agents', [])
        require(isinstance(approved, list), 'invalid_approved_agents')
        approved = [absolute(path) for path in approved]
        def uninspected(path, error):
            code = error.code if isinstance(error, CheckError) else 'survey_acquisition_unknown'
            survey_unknown.append(dict(path=path, code=code))

        for purpose, parent_path in (('runner_siblings', os.path.dirname(root)), ('launch_agents', os.path.dirname(plist))):
            try:
                parent = stack.enter_context(CheckedPath(parent_path, 'directory'))
                children = os.listdir(parent.fd)
                parent.verify()
            except (CheckError, OSError) as error:
                uninspected(parent_path, error)
                continue
            for child in children:
                path = os.path.join(parent_path, child)
                if purpose == 'launch_agents':
                    if child.endswith('.plist') and path != plist and path not in approved:
                        other_agents.append(path)
                    continue
                if path == root:
                    continue
                try:
                    st = os.stat(child, dir_fd=parent.fd, follow_symlinks=False)
                    if stat.S_ISDIR(st.st_mode):
                        with CheckedPath(path, 'directory') as candidate:
                            if '.runner' in os.listdir(candidate.fd):
                                other_runners.append(path)
                            candidate.verify()
                    elif stat.S_ISLNK(st.st_mode):
                        survey_unknown.append(dict(path=path, code='symlink_uninspected'))
                except (CheckError, OSError) as error:
                    uninspected(path, error)
            try:
                parent.verify()
            except (CheckError, OSError) as error:
                uninspected(parent_path, error)
        require(account_identity(name) == expected_account, 'account_identity_changed', 1)
        for checked in retained:
            checked.verify()
    result = dict(account=expected_account, paths=facts, other_runners=sorted(other_runners), unconfirmed_agents=sorted(other_agents),
                  uninspected=survey_unknown, scope=manifest.get('scope', 'runner'), survey='specified_paths_and_direct_siblings_only')
    if absent:
        result['check'] = 'partial_resume_required'
        return result, 1
    if manifest.get('scope') == 'account' and (other_runners or other_agents or survey_unknown):
        result['check'] = 'additional_use_requires_review'
        return result, 1
    return result, 0


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise CheckError('invalid_arguments')


def main(argv=None):
    parser = Parser(description=__doc__)
    sub = parser.add_subparsers(dest='stage', required=True)
    p = sub.add_parser('runner'); p.add_argument('--manifest', required=True)
    p = sub.add_parser('acl-snapshot'); p.add_argument('--path', required=True)
    p = sub.add_parser('acl-plan'); p.add_argument('--baseline', required=True); p.add_argument('--current', required=True); p.add_argument('--subject', required=True)
    p = sub.add_parser('parent'); p.add_argument('--path', required=True)
    for flag in ('uid', 'device', 'inode'):
        p.add_argument('--' + flag, type=int, required=True)
    try:
        args = parser.parse_args(argv)
    except CheckError:
        print(json.dumps(dict(stage='input', check='failed', code='invalid_arguments')))
        return 2
    except SystemExit as error:
        return error.code
    try:
        if args.stage == 'runner':
            result, status = runner_check(load(args.manifest))
        elif args.stage == 'acl-snapshot':
            result, status = acl_snapshot(args.path), 0
        elif args.stage == 'acl-plan':
            result, status = acl_plan(load(args.baseline), load(args.current), args.subject), 0
        else:
            result, status = parent_check(args.path, args.uid, args.device, args.inode)
        result.update(stage=args.stage, check=result.get('check', 'matched' if status == 0 else 'review_required'), code='matched' if status == 0 else 'review_required')
    except CheckError as error:
        status = error.status
        result = dict(stage=args.stage, check='failed', code=error.code)
        if error.native_exit is not None:
            result['native_exit'] = error.native_exit
    except (OSError, ValueError, TypeError, RecursionError, OverflowError):
        status = 2
        result = dict(stage=args.stage, check='failed', code='acquisition_or_input_unknown')
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return status


if __name__ == '__main__':
    sys.exit(main())
