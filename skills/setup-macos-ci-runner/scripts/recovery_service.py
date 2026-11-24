#!/usr/bin/env python3
"""Unprivileged, fixed-target macOS runner recovery socket service."""
import argparse
import ctypes
import fcntl
import hashlib
import json
import os
import re
import selectors
import signal
import socket
import stat
import subprocess
import sys
import time

ROOT = '/Library/Application Support/CodexRunnerRecovery'
REQUEST_LIMIT = 1024
RESPONSE_LIMIT = 256 * 1024
NATIVE_LIMIT = 256 * 1024
PS_LIMIT = 2 * 1024 * 1024
LOG_SCAN_LIMIT = 4096
LOG_SCAN_SECONDS = 2.0
IO_SECONDS = 3.0
NATIVE_SECONDS = 10.0
COOLDOWN_SECONDS = 300.0
LOG_BYTES = 64 * 1024
MAX_PROCESSES = 256
LABEL = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,179}\Z')
USER = re.compile(r'[a-z_][a-z0-9_-]{0,31}\Z')
CONFIG_KEYS = {'version', 'ci_user', 'ci_home', 'ci_uid', 'caller_uids', 'runner_root',
               'runner_label', 'helper_label', 'base', 'runtime', 'socket', 'python'}


class RecoveryError(Exception):
    def __init__(self, code):
        self.code = code


def fail(code):
    raise RecoveryError(code)


def error(code):
    return {'ok': False, 'outcome': 'unknown', 'error': code}


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            fail('invalid_json')
        result[key] = value
    return result


def decode_json(data):
    try:
        return json.loads(data.decode('utf-8'), object_pairs_hook=unique_object,
                          parse_constant=lambda value: fail('invalid_json'))
    except (ValueError, UnicodeError, RecursionError):
        fail('invalid_json')


def absolute_path(value):
    return (isinstance(value, str) and value.startswith('/') and not value.startswith('//') and value != '/'
            and not any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in value)
            and os.path.normpath(value) == value)


def validate_config(config, effective_uid=None):
    if not isinstance(config, dict) or set(config) != CONFIG_KEYS:
        fail('invalid_config')
    uid = config['ci_uid']
    if (type(config['version']) is not int or config['version'] != 1
            or type(uid) is not int or uid <= 0
            or not isinstance(config['ci_user'], str) or not USER.fullmatch(config['ci_user'])):
        fail('invalid_config')
    if effective_uid is not None and uid != effective_uid:
        fail('identity_mismatch')
    callers = config['caller_uids']
    if (not isinstance(callers, list) or not callers
            or any(type(value) is not int or value <= 0 or value == uid for value in callers)
            or len(set(callers)) != len(callers)):
        fail('invalid_config')
    for key in ('ci_home', 'runner_root', 'python', 'base', 'runtime', 'socket'):
        if not absolute_path(config[key]):
            fail('invalid_config')
    if (os.path.commonpath([config['ci_home'], config['runner_root']]) != config['ci_home']
            or config['ci_home'] == config['runner_root']):
        fail('invalid_config')
    for key in ('runner_label', 'helper_label'):
        if not isinstance(config[key], str) or not LABEL.fullmatch(config[key]):
            fail('invalid_config')
    digest = hashlib.sha256(('{}\0{}\0{}'.format(uid, config['runner_label'], config['runner_root'])).encode()).hexdigest()[:16]
    base = ROOT + '/' + digest
    if (config['base'] != base or config['runtime'] != base + '/runtime'
            or config['socket'] != base + '/runtime/recovery.sock'
            or config['helper_label'] != 'com.codex.runner-recovery.' + digest
            or config['runner_label'] == config['helper_label']):
        fail('invalid_config')
    return config


def secure_root_path(path, file_mode=None):
    """Reject symlinks and non-root/group-writable ancestors including the leaf."""
    if not absolute_path(path) or os.path.realpath(path) != path:
        fail('unsafe_installation')
    current = '/'
    parts = path.strip('/').split('/')
    for index, part in enumerate(parts):
        current = os.path.join(current, part)
        info = os.lstat(current)
        leaf_file = index == len(parts) - 1 and file_mode is not None
        if (info.st_uid != 0 or info.st_mode & 0o022 or os.access(current, os.W_OK)
                or (not stat.S_ISREG(info.st_mode) if leaf_file else not stat.S_ISDIR(info.st_mode))):
            fail('unsafe_installation')
        if leaf_file and stat.S_IMODE(info.st_mode) != file_mode:
            fail('unsafe_installation')


def load_config(path):
    secure_root_path(path, 0o444)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        data = os.read(fd, 16385)
    finally:
        os.close(fd)
    if len(data) > 16384:
        fail('invalid_config')
    config = validate_config(decode_json(data), os.geteuid())
    if (path != config['base'] + '/config.json'
            or os.path.abspath(__file__) != config['base'] + '/recovery_service.py'):
        fail('unsafe_installation')
    secure_root_path(config['base'] + '/recovery_service.py', 0o444)
    secure_root_path(config['base'])
    runtime = os.lstat(config['runtime'])
    if (not stat.S_ISDIR(runtime.st_mode) or runtime.st_uid != config['ci_uid']
            or stat.S_IMODE(runtime.st_mode) != 0o755
            or os.path.realpath(config['runtime']) != config['runtime']):
        fail('unsafe_runtime')
    return config


def peer_uid(connection):
    """Ask Darwin for the kernel-authenticated effective peer UID."""
    library = ctypes.CDLL('/usr/lib/libSystem.B.dylib', use_errno=True)
    function = library.getpeereid
    function.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint)]
    function.restype = ctypes.c_int
    uid, gid = ctypes.c_uint(), ctypes.c_uint()
    if function(connection.fileno(), ctypes.byref(uid), ctypes.byref(gid)) != 0:
        fail('peer_unavailable')
    return uid.value


def bounded_native(argv, total_deadline=None, output_limit=None):
    """Return bounded stdout only on successful exit; never expose command errors."""
    limit = NATIVE_LIMIT if output_limit is None else output_limit
    process = None
    selector = selectors.DefaultSelector()
    stdout = bytearray()
    total = 0
    try:
        process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, shell=False, close_fds=True,
                                   env={'PATH': '/usr/bin:/bin:/usr/sbin:/sbin', 'LC_ALL': 'C'})
        for stream in (process.stdout, process.stderr):
            os.set_blocking(stream.fileno(), False)
            selector.register(stream, selectors.EVENT_READ)
        deadline = time.monotonic() + NATIVE_SECONDS
        if total_deadline is not None:
            deadline = min(deadline, total_deadline)
        while selector.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                fail('native_timeout')
            for key, unused in selector.select(remaining):
                chunk = os.read(key.fd, min(65536, limit - total + 1))
                if not chunk:
                    selector.unregister(key.fileobj)
                    continue
                total += len(chunk)
                if total > limit:
                    fail('native_output_limit')
                if key.fileobj is process.stdout:
                    stdout.extend(chunk)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            fail('native_timeout')
        try:
            code = process.wait(timeout=remaining)
        except subprocess.TimeoutExpired:
            fail('native_timeout')
        if code != 0:
            fail('native_failed')
        return stdout.decode('utf-8', errors='replace')
    except OSError:
        fail('native_failed')
    finally:
        selector.close()
        if process is not None:
            if process.poll() is None:
                process.kill()
                process.wait()
            for stream in (process.stdout, process.stderr):
                if stream is not None:
                    stream.close()


def launch_state(output):
    result = {}
    patterns = {'state': r'^\s*state = ([A-Za-z_-]{1,32})\s*$',
                'pid': r'^\s*pid = ([0-9]{1,10})\s*$',
                'last_exit_code': r'^\s*last exit code = (-?[0-9]{1,10})\s*$'}
    for key, pattern in patterns.items():
        matches = re.findall(pattern, output, re.MULTILINE)
        if len(matches) == 1:
            result[key] = matches[0] if key == 'state' else int(matches[0])
    return result


def process_state(output, config, previously_seen=None):
    processes = {}
    roots = set()
    prefix = config['runner_root'] + '/'
    runner_program = re.compile(r'bin(?:\.[0-9]+\.[0-9]+\.[0-9]+)?/Runner\.(?:Listener|Worker)\Z')
    for line in output.splitlines():
        fields = line.strip().split(None, 4)
        if len(fields) != 5:
            continue
        uid, pid, ppid, elapsed, command = fields
        if not uid.isdigit() or int(uid) != config['ci_uid'] or not pid.isdigit() or not ppid.isdigit():
            continue
        if not re.fullmatch(r'[0-9:-]{1,32}', elapsed):
            continue
        executable = command.strip()
        name = os.path.basename(executable)
        if not re.fullmatch(r'[A-Za-z0-9_.+-]{1,64}', name):
            name = 'other'
        identifier = int(pid)
        processes[identifier] = dict(uid=int(uid), pid=identifier, ppid=int(ppid), etime=elapsed, comm=name)
        if executable.startswith(prefix) and runner_program.fullmatch(executable[len(prefix):]):
            roots.add(identifier)
    selected = roots | (set(previously_seen or ()) & processes.keys())
    while True:
        children = {pid for pid, value in processes.items() if value['ppid'] in selected}
        expanded = selected | children
        if expanded == selected:
            break
        selected = expanded
    ordered = sorted(selected)
    return {'processes': [processes[pid] for pid in ordered[:MAX_PROCESSES]],
            'processes_truncated': len(ordered) > MAX_PROCESSES}


def open_directory(path):
    """Walk from / with directory FDs so no component follows a symlink."""
    if not absolute_path(path):
        fail('unsafe_logs')
    fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
    try:
        for component in path.strip('/').split('/'):
            next_fd = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        return fd
    except BaseException:
        os.close(fd)
        raise


EVENTS = [('session_already_exists', re.compile(r'(?:session already exists|session for this runner already exists)', re.I)),
          ('listening', re.compile(r'listening for jobs', re.I)),
          ('job_started', re.compile(r'(?:running job:|job request received|starting job:)', re.I)),
          ('job_completed', re.compile(r'(?:job .*completed with result|job completed|finish job request)', re.I)),
          ('connection_lost', re.compile(r'(?:connection .*lost|connection .*reset|failed to connect|connection closed)', re.I))]
TIMESTAMP = re.compile(r'(?<![0-9])([0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,7})?Z?)(?![0-9])')


def log_events(config, clock=time.monotonic):
    root_fd = None
    diag_fd = None
    handles = []
    scan_truncated = False
    deadline = clock() + LOG_SCAN_SECONDS
    scanned = 0
    try:
        root_fd = open_directory(config['runner_root'])
        diag_fd = os.open('_diag', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root_fd)
        # Retain at most two descriptors, even if the directory contains many logs.
        with os.scandir(diag_fd) as entries:
            for entry in entries:
                if scanned >= LOG_SCAN_LIMIT or clock() >= deadline:
                    scan_truncated = True
                    break
                scanned += 1
                if not re.fullmatch(r'(Runner|Worker)_[^/\x00]{1,200}\.log', entry.name):
                    continue
                try:
                    fd = os.open(entry.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=diag_fd)
                except OSError:
                    continue
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode):
                    os.close(fd)
                    continue
                handles.append((info.st_mtime_ns, entry.name, fd))
                handles.sort(key=lambda item: (item[0], item[1]), reverse=True)
                if len(handles) > 2:
                    os.close(handles.pop()[2])
        events = []
        for unused_mtime, name, fd in handles:
            size = os.fstat(fd).st_size
            offset = max(0, size - LOG_BYTES)
            data = os.pread(fd, LOG_BYTES, offset)
            if offset:
                data = data.partition(b'\n')[2]
            for line in data.decode('utf-8', errors='replace').splitlines():
                timestamp = TIMESTAMP.search(line)
                if timestamp is None:
                    continue
                for event, pattern in EVENTS:
                    if pattern.search(line):
                        events.append(dict(source='runner' if name.startswith('Runner_') else 'worker',
                                           timestamp=timestamp.group(1), event=event))
                        break
                if len(events) >= 256:
                    return {'ok': True, 'outcome': 'observed', 'events': events, 'truncated': True, 'scan_truncated': scan_truncated}
        return {'ok': True, 'outcome': 'observed', 'events': events, 'truncated': scan_truncated, 'scan_truncated': scan_truncated}
    except OSError:
        fail('logs_unavailable')
    finally:
        for unused_mtime, unused_name, fd in handles:
            os.close(fd)
        for fd in (diag_fd, root_fd):
            if fd is not None:
                os.close(fd)


class RecoveryService:
    def __init__(self, config, native=bounded_native, clock=time.monotonic, peer=peer_uid):
        self.config = config
        self.native = native
        self.clock = clock
        self.peer = peer
        self.last_restart = None
        self.instance_id = os.urandom(16).hex()
        self.previous_pids = None
        self.previous_snapshot_complete = False

    def dispatch(self, request):
        if (not isinstance(request, dict) or set(request) != {'op'}
                or request['op'] not in ('status', 'logs', 'restart')):
            fail('invalid_request')
        operation = request['op']
        if operation == 'logs':
            return dict(log_events(self.config), instance_id=self.instance_id)
        target = 'gui/{}/{}'.format(self.config['ci_uid'], self.config['runner_label'])
        if operation == 'restart':
            now = self.clock()
            if self.last_restart is not None and now - self.last_restart < COOLDOWN_SECONDS:
                fail('cooldown')
            # A timeout or lost response must not enable an immediate retry.
            self.last_restart = now
            self.native(['/bin/launchctl', 'kickstart', '-k', '-p', target])
            return {'ok': True, 'outcome': 'requested', 'recovery': 'unverified', 'instance_id': self.instance_id}
        deadline = time.monotonic() + 20.0
        def run(argv, limit=None):
            if self.native is bounded_native:
                return self.native(argv, total_deadline=deadline, output_limit=limit)
            return self.native(argv)
        state = launch_state(run(['/bin/launchctl', 'print', target]))
        manager = run(['/bin/launchctl', 'manageruid']).strip()
        if not re.fullmatch(r'[0-9]{1,10}', manager):
            fail('manager_unknown')
        processes = process_state(run(['/bin/ps', '-U', str(self.config['ci_uid']), '-o',
                                       'uid,pid,ppid,etime,comm'], PS_LIMIT),
                                  self.config, self.previous_pids)
        previous_available = self.previous_pids is not None
        previous_complete = self.previous_snapshot_complete
        # Keep live observed descendants across reparenting. PID reuse is retained
        # conservatively; this service never kills a PID or claims recovery.
        self.previous_pids = {item['pid'] for item in processes['processes']}
        self.previous_snapshot_complete = not processes['processes_truncated']
        return dict(ok=True, outcome='observed', target=target, manageruid=int(manager),
                    service=state, instance_id=self.instance_id,
                    previous_snapshot_available=previous_available,
                    previous_snapshot_complete=previous_complete, **processes)

    def handle(self, connection):
        try:
            # Never read caller-controlled bytes until kernel credentials pass.
            if self.peer(connection) not in self.config['caller_uids']:
                fail('unauthorized')
            deadline = time.monotonic() + IO_SECONDS
            data = bytearray()
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    fail('request_timeout')
                connection.settimeout(remaining)
                chunk = connection.recv(REQUEST_LIMIT - len(data) + 1)
                if not chunk:
                    break
                data.extend(chunk)
                if len(data) > REQUEST_LIMIT:
                    fail('request_too_large')
            response = self.dispatch(decode_json(bytes(data)))
        except (socket.timeout, TimeoutError):
            response = error('request_timeout')
        except RecoveryError as exc:
            response = error(exc.code)
        except Exception:
            response = error('operation_failed')
        response['instance_id'] = self.instance_id
        encoded = json.dumps(response, separators=(',', ':'), ensure_ascii=True).encode('ascii')
        if len(encoded) > RESPONSE_LIMIT:
            encoded = json.dumps(dict(error('response_too_large'), instance_id=self.instance_id)).encode('ascii')
        try:
            connection.settimeout(IO_SECONDS)
            connection.sendall(encoded)
        except OSError:
            pass
        finally:
            connection.close()


def owned_socket(path, uid):
    info = os.lstat(path)
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != uid:
        fail('unsafe_socket')
    return info


def serve(config):
    lock = None
    listener = None
    bound = None
    lock_path = config['runtime'] + '/service.lock'
    try:
        lock = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        info = os.fstat(lock)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != config['ci_uid'] or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1:
            fail('unsafe_lock')
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fail('already_running')
        try:
            owned_socket(config['socket'], config['ci_uid'])
        except FileNotFoundError:
            pass
        else:
            os.unlink(config['socket'])
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        listener.bind(config['socket'])
        bound = owned_socket(config['socket'], config['ci_uid'])
        os.chmod(config['socket'], 0o666)
        listener.listen(8)
        service = RecoveryService(config)
        while True:
            connection, unused = listener.accept()
            service.handle(connection)
    finally:
        if listener is not None:
            listener.close()
        if bound is not None:
            try:
                current = owned_socket(config['socket'], config['ci_uid'])
                if (current.st_dev, current.st_ino) == (bound.st_dev, bound.st_ino):
                    os.unlink(config['socket'])
            except (FileNotFoundError, RecoveryError):
                pass
        if lock is not None:
            os.close(lock)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', nargs='?', choices=('serve',), default='serve')
    parser.add_argument('--config', required=True)
    args = parser.parse_args(argv)
    try:
        if os.geteuid() == 0:
            fail('root_forbidden')
        signal.signal(signal.SIGTERM, lambda unused_signum, unused_frame: (_ for _ in ()).throw(KeyboardInterrupt()))
        serve(load_config(args.config))
    except (RecoveryError, OSError):
        # launchd receives only a failure code; paths/output/secrets never enter logs.
        return 2
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == '__main__':
    sys.exit(main())
