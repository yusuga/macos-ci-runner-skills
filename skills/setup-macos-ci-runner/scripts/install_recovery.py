#!/usr/bin/env python3
"""One-time root bundle placement only; never executes CI code or touches runner services."""
import argparse
import json
import os
from pathlib import Path
import pwd
import stat
import subprocess
import sys

import importlib.util

_spec = importlib.util.spec_from_file_location('render_recovery', Path(__file__).with_name('render_recovery.py'))
render_recovery = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(render_recovery)


def no_acl(path):
    result = subprocess.run(['/bin/ls', '-lde', path], stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, timeout=5, check=False)
    if result.returncode != 0 or len(result.stdout) > 8192 or len(result.stdout.splitlines()) != 1:
        raise ValueError('extended_acl_or_unreadable')


def directory(parent_fd, name, create=False):
    created = False
    if create:
        try:
            os.mkdir(name, 0o755, dir_fd=parent_fd)
            created = True
        except FileExistsError:
            pass
    descriptor = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
    info = os.fstat(descriptor)
    if created and info.st_uid == 0:
        os.fchmod(descriptor, 0o755)
        info = os.fstat(descriptor)
    if info.st_uid != 0 or stat.S_IMODE(info.st_mode) != 0o755:
        os.close(descriptor)
        raise ValueError('unsafe_root_directory')
    return descriptor


def exclusive_or_equal(parent_fd, name, content):
    """Never replace a root artifact; partial setup can resume only on exact equality."""
    try:
        descriptor = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                             0o444, dir_fd=parent_fd)
    except FileExistsError:
        descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent_fd)
        with os.fdopen(descriptor, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
                    or stat.S_IMODE(info.st_mode) != 0o444 or info.st_size != len(content)
                    or stream.read(len(content) + 1) != content):
                raise ValueError('existing_artifact_mismatch')
        return False
    with os.fdopen(descriptor, 'wb') as stream:
        stream.write(content)
        stream.flush()
        os.fchmod(stream.fileno(), 0o444)
    return True


def place_bundle(config, service_bytes):
    """Caller has authenticated locally and checked inputs; target is derived, never arbitrary."""
    paths = render_recovery.manifest(config)
    descriptors = []
    created = []
    try:
        descriptor = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
        descriptors.append(descriptor)
        current = ''
        for component in config['base'].strip('/').split('/'):
            current += '/' + component
            # Only the fixed product parent and derived leaf may be created.
            create = current == render_recovery.ROOT or current == config['base']
            descriptor = directory(descriptor, component, create=create)
            descriptors.append(descriptor)
            no_acl(current)
        payloads = {'config.json': (json.dumps(config, sort_keys=True, indent=2) + '\n').encode(),
                    'recovery_service.py': service_bytes}
        for name, data in payloads.items():
            if exclusive_or_equal(descriptor, name, data):
                created.append(name)
            no_acl(config['base'] + '/' + name)
        try:
            os.mkdir('runtime', 0o700, dir_fd=descriptor)
        except FileExistsError:
            runtime_fd = os.open('runtime', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
            with _CloseFD(runtime_fd):
                info = os.fstat(runtime_fd)
                if info.st_uid != config['ci_uid'] or stat.S_IMODE(info.st_mode) != 0o755:
                    raise ValueError('unsafe_existing_runtime')
        else:
            runtime_fd = os.open('runtime', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
            with _CloseFD(runtime_fd):
                os.fchown(runtime_fd, config['ci_uid'], pwd.getpwuid(config['ci_uid']).pw_gid)
                os.fchmod(runtime_fd, 0o755)
            created.append('runtime')
        no_acl(config['runtime'])
        return dict(ok=True, action='bundle_placed_only', created=created, **paths)
    finally:
        for descriptor in reversed(descriptors):
            os.close(descriptor)


class _CloseFD:
    def __init__(self, descriptor):
        self.descriptor = descriptor

    def __enter__(self):
        return self.descriptor

    def __exit__(self, *unused):
        os.close(self.descriptor)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('ci-user', 'ci-home', 'runner-root', 'runner-label', 'python'):
        parser.add_argument('--' + name, required=True)
    parser.add_argument('--ci-uid', type=int, required=True)
    parser.add_argument('--caller-uid', type=int, action='append', required=True)
    args = parser.parse_args(argv)
    if os.geteuid() != 0:
        parser.error('initial local administrator authentication is required')
    try:
        config = render_recovery.make_config(args.ci_user, args.ci_home, args.ci_uid,
                                             args.caller_uid, args.runner_root, args.runner_label, args.python)
        identity = pwd.getpwnam(args.ci_user)
        if identity.pw_uid != args.ci_uid or identity.pw_dir != args.ci_home:
            raise ValueError('account_mismatch')
        # Execute this installer only from administrator-controlled, reviewed skill files.
        source = Path(__file__).with_name('recovery_service.py')
        info = source.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_mode & 0o022
                or info.st_uid not in (0, int(os.environ.get('SUDO_UID', '0')))):
            raise ValueError('untrusted_source')
        data = source.read_bytes()
        if len(data) > 256 * 1024:
            raise ValueError('source_limit')
        print(json.dumps(place_bundle(config, data), sort_keys=True))
        return 0
    except (OSError, ValueError, subprocess.TimeoutExpired):
        # Preserve partial placement for explicit inspection; never roll back a live service.
        print(json.dumps({'ok': False, 'error': 'placement_failed', 'partial_state_requires_inspection': True}))
        return 2


if __name__ == '__main__':
    sys.exit(main())
