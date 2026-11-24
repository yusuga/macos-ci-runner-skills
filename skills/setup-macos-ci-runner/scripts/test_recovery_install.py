#!/usr/bin/env python3
"""Local placement invariants and read-only checker IPC; no privileged installation."""
import importlib.util
import json
import os
from pathlib import Path
import socket
import stat
import tempfile
import threading
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent


def load(name):
    spec = importlib.util.spec_from_file_location(name, HERE / (name + '.py'))
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


install = load('install_recovery')
checker = load('check_recovery')
_real_fstat = os.fstat


def root_stat(fd):
    values = list(_real_fstat(fd))
    values[4] = 0
    return os.stat_result(values)


class PlacementTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='ri.')
        self.path = Path(self.tmp.name)
        self.fd = os.open(str(self.path), os.O_RDONLY | os.O_DIRECTORY)

    def tearDown(self):
        os.close(self.fd)
        self.tmp.cleanup()

    def test_create_then_exact_resume_and_no_overwrite(self):
        with mock.patch.object(install.os, 'fstat', side_effect=root_stat):
            self.assertTrue(install.exclusive_or_equal(self.fd, 'code', b'original'))
            self.assertFalse(install.exclusive_or_equal(self.fd, 'code', b'original'))
            with self.assertRaises(ValueError):
                install.exclusive_or_equal(self.fd, 'code', b'new-code')
        self.assertEqual((self.path / 'code').read_bytes(), b'original')
        self.assertEqual(stat.S_IMODE((self.path / 'code').stat().st_mode), 0o444)

    def test_symlink_and_hardlink_do_not_replace_target(self):
        (self.path / 'target').write_bytes(b'secret')
        (self.path / 'link').symlink_to('target')
        with self.assertRaises(OSError):
            install.exclusive_or_equal(self.fd, 'link', b'secret')
        os.chmod(str(self.path / 'target'), 0o444)
        os.link(str(self.path / 'target'), str(self.path / 'hard'))
        with mock.patch.object(install.os, 'fstat', side_effect=root_stat):
            with self.assertRaises(ValueError):
                install.exclusive_or_equal(self.fd, 'hard', b'secret')
        self.assertEqual((self.path / 'target').read_bytes(), b'secret')

    def test_new_directory_mode_under_private_umask(self):
        previous = os.umask(0o077)
        try:
            with mock.patch.object(install.os, 'fstat', side_effect=root_stat):
                fd = install.directory(self.fd, 'bundle', create=True)
                os.close(fd)
        finally:
            os.umask(previous)
        self.assertEqual(stat.S_IMODE((self.path / 'bundle').stat().st_mode), 0o755)

    def test_existing_unsafe_directory_is_preserved_and_rejected(self):
        (self.path / 'existing').mkdir(mode=0o700)
        with mock.patch.object(install.os, 'fstat', side_effect=root_stat):
            with self.assertRaises(ValueError):
                install.directory(self.fd, 'existing', create=True)
        self.assertEqual(stat.S_IMODE((self.path / 'existing').stat().st_mode), 0o700)

    def test_acl_and_native_failure_fail_closed(self):
        for code, output in [(0, b'mode name\n 0: user:test allow write\n'), (1, b'')]:
            result = mock.Mock(returncode=code, stdout=output)
            with mock.patch.object(install.subprocess, 'run', return_value=result):
                with self.assertRaises(ValueError):
                    install.no_acl('/unused')

    @unittest.skipUnless(os.uname().sysname == 'Darwin', 'Darwin peer credentials required')
    def test_checker_real_socket_is_read_only(self):
        address = str(self.path / 's')
        self.assertLessEqual(len(os.fsencode(address)), 103, 'set TMPDIR to a shorter absolute path')
        received = []
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
            server.bind(address)
            server.listen(2)
            def answer():
                for unused in range(2):
                    connection, _ = server.accept()
                    with connection:
                        connection.settimeout(3)
                        chunks = []
                        while True:
                            chunk = connection.recv(1024)
                            if not chunk:
                                break
                            chunks.append(chunk)
                        received.append(json.loads(b''.join(chunks)))
                        response = dict(ok=True, manageruid=os.geteuid(), processes_truncated=False)
                        connection.sendall(json.dumps(response).encode())
            thread = threading.Thread(target=answer, daemon=True)
            thread.start()
            for operation in ('status', 'logs'):
                self.assertTrue(checker.observe(address, os.geteuid(), operation)['ok'])
            thread.join(3)
            self.assertFalse(thread.is_alive())
        self.assertEqual(received, [{'op': 'status'}, {'op': 'logs'}])
        with self.assertRaises(ValueError):
            checker.observe(address, os.geteuid(), 'restart')


if __name__ == '__main__':
    unittest.main()
