#!/usr/bin/env python3
"""Isolated unit and UNIX-socket tests. Never touch launchd services."""
import importlib.util
import fcntl
import json
import os
from pathlib import Path
import plistlib
import socket
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent


def module(name):
    spec = importlib.util.spec_from_file_location(name, HERE / (name + '.py'))
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result

s = module('recovery_service')
r = module('render_recovery')


def config():
    return r.make_config('build-fixture', '/Users/build-fixture', 41002, [41001], '/Users/build-fixture/runner', 'actions.runner.repo', '/usr/bin/python3')


class RecoveryTests(unittest.TestCase):
    def test_config_render_roundtrip(self):
        value = config()
        self.assertEqual(s.validate_config(value, 41002), value)
        paths = r.manifest(value)
        plist = plistlib.loads(plistlib.dumps(r.launchagent(value)))
        self.assertEqual(plist['ProgramArguments'], ['/usr/bin/python3', '-I', '-B', paths['script'], '--config', paths['config']])
        self.assertEqual(plist['EnvironmentVariables'], dict(HOME='/Users/build-fixture', USER='build-fixture', LOGNAME='build-fixture', PATH='/usr/bin:/bin:/usr/sbin:/sbin'))
        self.assertEqual(plist['StandardOutPath'], '/dev/null')
        self.assertNotEqual(plist['Label'], value['runner_label'])
        self.assertLess(len(value['socket'].encode()), 104)

    def test_bad_config(self):
        changes = [{'ci_uid': 0}, {'ci_uid': True}, {'caller_uids': [0]}, {'caller_uids': [41002]},
                   {'caller_uids': [41001, 41001]}, {'caller_uids': []}, {'runner_root': '/other'},
                   {'runner_root': '/Users/build-fixture'}, {'runner_root': '/Users/build-fixture/../runner'},
                   {'runner_label': 'a/b'}, {'python': 'python3'}, {'helper_label': 'actions.runner.repo'},
                   {'socket': '/tmp/x'}, {'version': True}, {'extra': 1}]
        for change in changes:
            with self.subTest(change=change), self.assertRaises(s.RecoveryError):
                s.validate_config(dict(config(), **change), 41002)
        with self.assertRaises(s.RecoveryError):
            s.validate_config(config(), 41001)

    def test_bad_render_inputs(self):
        original = dict(ci_user='build-fixture', ci_home='/Users/build-fixture', ci_uid=41002, caller_uids=[41001], runner_root='/Users/build-fixture/runner', runner_label='actions.runner.repo', python='/usr/bin/python3')
        for change in ({'ci_uid': 0}, {'ci_user': 'bad user'}, {'caller_uids': [41002]},
                       {'caller_uids': [0]}, {'caller_uids': [41001, 41001]}, {'runner_root': '/Users/build-fixturex/runner'},
                       {'python': '/usr/bin/../python'}, {'python': '/usr/bin/python\n3'},
                       {'runner_root': '//Users/build-fixture/runner'}, {'runner_label': 'x\ny'}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                r.make_config(**dict(original, **change))

    def exchange(self, data, peer=None, native=None, finish=True):
        server, client = socket.socketpair()
        value = config()
        value['caller_uids'] = [os.geteuid()]
        service = s.RecoveryService(value, native=native or (lambda argv: ''), peer=peer or s.peer_uid)
        worker = threading.Thread(target=service.handle, args=(server,))
        worker.start()
        client.settimeout(4)
        try:
            if data:
                try:
                    client.sendall(data)
                except BrokenPipeError:
                    pass
            if finish:
                client.shutdown(socket.SHUT_WR)
            chunks = bytearray()
            while True:
                chunk = client.recv(65536)
                if not chunk:
                    break
                chunks.extend(chunk)
            return json.loads(chunks)
        finally:
            client.close()
            worker.join(4)
            self.assertFalse(worker.is_alive())

    @unittest.skipUnless(sys.platform == 'darwin', 'Darwin getpeereid API')
    def test_actual_socket_peer_authentication(self):
        left, right = socket.socketpair()
        try:
            self.assertEqual(s.peer_uid(left), os.geteuid())
        finally:
            left.close()
            right.close()
        self.assertEqual(self.exchange(b'{"op":"restart"}')['outcome'], 'requested')

    def test_rejected_peer_not_read(self):
        result = self.exchange(b'', peer=lambda connection: 99999, finish=False)
        self.assertEqual(result['error'], 'unauthorized')

    def test_invalid_requests(self):
        payloads = [b'{}', b'{"op":"exec"}', b'{"op":"status","label":"other"}',
                    b'{"op":"status","op":"restart"}', b'{"op":[]}', b'[]', b'null',
                    b'{"op":"status"}\n{}', b'\xff', b'{"op":NaN}']
        for data in payloads:
            with self.subTest(data=data):
                result = self.exchange(data, peer=lambda connection: os.geteuid())
                self.assertFalse(result['ok'])

    def test_oversize(self):
        result = self.exchange(b' ' * 1025, peer=lambda connection: os.geteuid())
        self.assertEqual(result['error'], 'request_too_large')

    def test_slow_request_deadline(self):
        with mock.patch.object(s, 'IO_SECONDS', .04):
            result = self.exchange(b'{', peer=lambda connection: os.geteuid(), finish=False)
        self.assertEqual(result['error'], 'request_timeout')

    def test_restart_fixed_target_and_cooldown(self):
        native = mock.Mock(return_value='SECRET PID=123')
        clock = mock.Mock(return_value=5)
        service = s.RecoveryService(config(), native=native, clock=clock)
        self.assertEqual(service.dispatch({'op': 'restart'}), dict(ok=True, outcome='requested', recovery='unverified', instance_id=service.instance_id))
        native.assert_called_once_with(['/bin/launchctl', 'kickstart', '-k', '-p', 'gui/41002/actions.runner.repo'])
        with self.assertRaises(s.RecoveryError) as caught:
            service.dispatch({'op': 'restart'})
        self.assertEqual(caught.exception.code, 'cooldown')
        clock.return_value = 305
        service.dispatch({'op': 'restart'})
        self.assertEqual(native.call_count, 2)

    def test_native_failure_unknown_and_no_retry(self):
        native = mock.Mock(side_effect=s.RecoveryError('native_timeout'))
        service = s.RecoveryService(config(), native=native)
        with self.assertRaises(s.RecoveryError):
            service.dispatch({'op': 'restart'})
        with self.assertRaises(s.RecoveryError) as caught:
            service.dispatch({'op': 'restart'})
        self.assertEqual(caught.exception.code, 'cooldown')
        self.assertEqual(native.call_count, 1)
        result = self.exchange(b'{"op":"restart"}', peer=lambda connection: os.geteuid(), native=native)
        self.assertEqual({key: value for key, value in result.items() if key != 'instance_id'},
                         dict(ok=False, outcome='unknown', error='native_timeout'))

    def test_status_whitelist_and_descendants(self):
        native = mock.Mock(side_effect=['state = running\npid = 123\nlast exit code = 0\nenvironment = SECRET\n', '41002\n',
                      '41002 123 1 01:03 /Users/build-fixture/runner/bin/Runner.Listener\n41002 124 123 00:01 /bin/bash\n41002 125 1 00:04 /other/bin/Runner.Worker\n41001 126 123 00:01 /bin/secret\n'])
        value = s.RecoveryService(config(), native=native).dispatch({'op': 'status'})
        self.assertEqual(value['service'], dict(state='running', pid=123, last_exit_code=0))
        self.assertEqual([process['pid'] for process in value['processes']], [123, 124])
        self.assertNotIn('SECRET', json.dumps(value))
        self.assertEqual(native.call_args_list[2].args[0], ['/bin/ps', '-U', '41002', '-o', 'uid,pid,ppid,etime,comm'])

    def test_versioned_orphan_worker_and_other_repository(self):
        data = ('41002 10 1 00:10 /Users/build-fixture/runner/bin/Runner.Listener\n'
                '41002 20 1 09:10 /Users/build-fixture/runner/bin.9.8.7/Runner.Worker\n'
                '41002 21 20 09:09 /bin/bash\n'
                '41002 22 1 09:10 /Users/build-fixture/other/bin.9.8.7/Runner.Worker\n'
                '41002 23 1 09:10 /Users/build-fixture/runner/bin.malicious/Runner.Worker\n'
                '41002 24 1 09:10 /Users/build-fixture/runner-extra/bin/Runner.Listener\n')
        value = s.process_state(data, config())
        self.assertEqual([item['pid'] for item in value['processes']], [10, 20, 21])
        self.assertNotIn('/Users/', json.dumps(value))

    def test_reparented_descendants_survive_status_and_pid_reuse(self):
        before = ('41002 10 1 00:10 /Users/build-fixture/runner/bin/Runner.Listener\n'
                  '41002 20 10 00:09 /bin/bash\n'
                  '41002 21 20 00:08 /usr/bin/xcodebuild\n')
        orphaned = '41002 20 1 00:10 /bin/bash\n41002 21 1 00:09 /usr/bin/xcodebuild\n'
        reused = '41002 20 1 00:01 /usr/bin/other\n'
        native = mock.Mock(side_effect=['state = running', '41002', before,
                                        'state = running', '41002', orphaned,
                                        'state = running', '41002', reused])
        service = s.RecoveryService(config(), native=native)
        first = service.dispatch({'op': 'status'})
        self.assertFalse(first['previous_snapshot_available'])
        second = service.dispatch({'op': 'status'})
        self.assertEqual(second['instance_id'], first['instance_id'])
        self.assertTrue(second['previous_snapshot_available'])
        self.assertTrue(second['previous_snapshot_complete'])
        self.assertEqual([item['pid'] for item in second['processes']], [20, 21])
        third = service.dispatch({'op': 'status'})
        self.assertEqual([item['pid'] for item in third['processes']], [20])
        replacement = s.RecoveryService(config(), native=mock.Mock(side_effect=['state = running', '41002', orphaned]))
        fresh = replacement.dispatch({'op': 'status'})
        self.assertNotEqual(first['instance_id'], fresh['instance_id'])
        self.assertFalse(fresh['previous_snapshot_available'])
        self.assertEqual(fresh['processes'], [])

    def test_logs_scan_time_deadline_and_count(self):
        with tempfile.TemporaryDirectory(prefix='rs.') as temporary:
            root = Path(temporary).resolve()
            (root / '_diag').mkdir()
            for index in range(4):
                (root / '_diag' / ('Runner_{}.log'.format(index))).write_text(
                    '2001-02-03T12:00:00Z Listening for Jobs\n')
            clock = mock.Mock(side_effect=[10.0, 10.1, 12.1])
            partial = s.log_events(dict(config(), runner_root=str(root)), clock=clock)
            self.assertTrue(partial['scan_truncated'])
            self.assertTrue(partial['truncated'])
            self.assertEqual(len(partial['events']), 1)
            with mock.patch.object(s, 'LOG_SCAN_LIMIT', 2):
                partial = s.log_events(dict(config(), runner_root=str(root)), clock=lambda: 1.0)
            self.assertTrue(partial['scan_truncated'])
            self.assertEqual(len(partial['events']), 2)

    def test_process_limit(self):
        data = '41002 1 0 00:01 /Users/build-fixture/runner/bin/Runner.Listener\n' + ''.join('41002 {} 1 00:01 /bin/bash\n'.format(pid) for pid in range(2, 302))
        value = s.process_state(data, config())
        self.assertEqual(len(value['processes']), 256)
        self.assertTrue(value['processes_truncated'])

    def test_logs_events_only_and_symlink_refused(self):
        with tempfile.TemporaryDirectory(prefix='rs.') as temporary:
            root = Path(temporary).resolve()
            diag = root / '_diag'
            diag.mkdir()
            secret = root / 'secret'
            secret.write_text('2001-02-03T12:00:00Z Listening for Jobs TOKEN=PRIVATE\n')
            (diag / 'Runner_secret.log').symlink_to(secret)
            (diag / 'Worker_20010203.log').write_text('2001-02-03T12:00:01Z Running job: SECRET\n2001-02-03T12:00:02Z Job ABC completed with result: SECRET\n')
            (diag / 'not_runner.log').write_text(secret.read_text())
            result = s.log_events(dict(config(), runner_root=str(root)))
            self.assertEqual([event['event'] for event in result['events']], ['job_started', 'job_completed'])
            self.assertNotIn('SECRET', json.dumps(result))
            self.assertNotIn('PRIVATE', json.dumps(result))
            self.assertNotIn('Runner_secret', json.dumps(result))

    def test_logs_parent_symlink_refused(self):
        with tempfile.TemporaryDirectory(prefix='rs.') as temporary:
            root = Path(temporary).resolve()
            (root / 'actual').mkdir()
            (root / 'link').symlink_to(root / 'actual')
            with self.assertRaises(s.RecoveryError):
                s.log_events(dict(config(), runner_root=str(root / 'link')))

    def test_log_tail_is_bounded(self):
        with tempfile.TemporaryDirectory(prefix='rs.') as temporary:
            root = Path(temporary).resolve()
            (root / '_diag').mkdir()
            (root / '_diag' / 'Runner_test.log').write_text('2001-02-03T12:00:00Z Listening for Jobs\n' + ('x' * (s.LOG_BYTES + 10)) + '\n2001-02-03T12:00:01Z Running job: SECRET\n')
            events = s.log_events(dict(config(), runner_root=str(root)))['events']
            self.assertEqual([event['event'] for event in events], ['job_started'])

    def test_native_output_cap_and_timeout(self):
        # Only isolated Python subprocesses, never launchctl/ps.
        with mock.patch.object(s, 'NATIVE_LIMIT', 1024):
            with self.assertRaises(s.RecoveryError) as caught:
                s.bounded_native([sys.executable, '-I', '-B', '-c', 'print("s" * 2048)'])
            self.assertEqual(caught.exception.code, 'native_output_limit')
        with mock.patch.object(s, 'NATIVE_SECONDS', .04):
            with self.assertRaises(s.RecoveryError) as caught:
                s.bounded_native([sys.executable, '-I', '-B', '-c', 'import time; time.sleep(1)'])
            self.assertEqual(caught.exception.code, 'native_timeout')
        with self.assertRaises(s.RecoveryError) as caught:
            s.bounded_native([sys.executable, '-I', '-B', '-c', 'import sys; print("SECRET", file=sys.stderr); sys.exit(1)'])
        self.assertEqual(caught.exception.code, 'native_failed')

    def test_response_limit(self):
        with mock.patch.object(s.RecoveryService, 'dispatch', return_value={'secret': 'a' * (s.RESPONSE_LIMIT + 1)}):
            result = self.exchange(b'{"op":"status"}', peer=lambda connection: os.geteuid())
        self.assertEqual(result['error'], 'response_too_large')

    def test_logs_only_latest_two_files(self):
        with tempfile.TemporaryDirectory(prefix='rs.') as temporary:
            root = Path(temporary).resolve()
            (root / '_diag').mkdir()
            for index in range(4):
                path = root / '_diag' / ('Runner_{}.log'.format(index))
                path.write_text('2001-02-03T12:00:0{}Z Listening for Jobs\n'.format(index))
                os.utime(path, (index + 1, index + 1))
            result = s.log_events(dict(config(), runner_root=str(root)))
            self.assertEqual(len(result['events']), 2)
            self.assertEqual({item['timestamp'] for item in result['events']},
                             {'2001-02-03T12:00:02Z', '2001-02-03T12:00:03Z'})

    def test_native_total_deadline(self):
        with self.assertRaises(s.RecoveryError) as caught:
            s.bounded_native([sys.executable, '-I', '-B', '-c', 'import time; time.sleep(1)'],
                             total_deadline=time.monotonic() + .04)
        self.assertEqual(caught.exception.code, 'native_timeout')

    def test_socket_cleanup_stale_and_lock(self):
        with tempfile.TemporaryDirectory(prefix='rs.') as temporary:
            runtime = Path(temporary)
            path = runtime / 's'
            self.assertLessEqual(len(os.fsencode(path)), 103, 'set TMPDIR to a shorter absolute path')
            value = dict(config(), runtime=str(runtime), socket=str(path), ci_uid=os.geteuid())
            stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                stale.bind(str(path))
            finally:
                stale.close()
            with mock.patch.object(socket.socket, 'accept', side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    s.serve(value)
            self.assertFalse(path.exists())
            lock = os.open(str(runtime / 'service.lock'), os.O_RDWR)
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with self.assertRaises(s.RecoveryError) as caught:
                    s.serve(value)
                self.assertEqual(caught.exception.code, 'already_running')
            finally:
                os.close(lock)
            (runtime / 'service.lock').unlink()
            (runtime / 'service.lock').symlink_to(runtime / 'other')
            with self.assertRaises(OSError):
                s.serve(value)

    def test_root_ancestor_acl_write_is_rejected(self):
        with mock.patch.object(s.os.path, 'realpath', side_effect=lambda path: path), \
             mock.patch.object(s.os, 'lstat') as lstat, \
             mock.patch.object(s.os, 'access', return_value=True):
            lstat.return_value = mock.Mock(st_uid=0, st_mode=0o040755)
            with self.assertRaises(s.RecoveryError) as caught:
                s.secure_root_path('/Library/example')
            self.assertEqual(caught.exception.code, 'unsafe_installation')

    def test_socket_symlink_is_not_owned_socket(self):
        with tempfile.TemporaryDirectory(prefix='rs.') as temporary:
            link = Path(temporary) / 'link'
            link.symlink_to(Path(temporary) / 'elsewhere')
            with self.assertRaises(s.RecoveryError):
                s.owned_socket(str(link), os.geteuid())


if __name__ == '__main__':
    unittest.main()
