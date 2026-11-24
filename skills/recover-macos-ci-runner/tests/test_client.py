#!/usr/bin/env python3
"""Local sockets only: no Runner, launchctl, privilege change, or GitHub calls."""

import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

SKILL = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("recovery_client", SKILL / "scripts/recovery_client.py")
client = importlib.util.module_from_spec(spec)
spec.loader.exec_module(client)


class LocalServer:
    def __init__(self, responder):
        self.directory = tempfile.TemporaryDirectory(prefix="rc.")
        self.path = os.path.join(self.directory.name, "s")
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            if len(os.fsencode(self.path)) > 103:
                raise ValueError("set TMPDIR to a shorter absolute path")
            self.listener.bind(self.path)
            self.listener.listen(1)
            self.listener.settimeout(2)
        except BaseException:
            self.listener.close()
            self.directory.cleanup()
            raise
        self.responder = responder
        self.received = None
        self.error = None
        self.thread = threading.Thread(target=self.serve, daemon=True)

    def serve(self):
        try:
            with self.listener.accept()[0] as connection:
                connection.settimeout(2)
                raw = bytearray()
                while True:
                    chunk = connection.recv(1024)
                    if not chunk:
                        break
                    raw.extend(chunk)
                    if len(raw) > client.REQUEST_LIMIT:
                        raise AssertionError("unbounded request")
                self.received = bytes(raw)
                self.responder(connection)
        except (BrokenPipeError, ConnectionResetError):
            pass  # Expected when a client rejects or times out.
        except BaseException as exc:
            self.error = exc

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.thread.join(3)
        self.listener.close()
        self.directory.cleanup()
        if self.thread.is_alive():
            raise AssertionError("local server did not finish")
        if self.error:
            raise self.error


class DecodeTests(unittest.TestCase):
    def test_nested_duplicates_and_non_json_values_refused(self):
        for raw in (b'{"ok":true,"ok":false}',
                    b'{"ok":true,"data":{"x":1,"x":2}}',
                    b'{"ok":true,"x":NaN}', b'{"ok":true,"x":1e999}',
                    b'{"ok":true}{}', b'{"ok":true,"x":"\xff"}'):
            with self.subTest(raw=raw), self.assertRaises(client.ClientError):
                client.decode_response(raw)

    def test_schema_and_size_enforced(self):
        for raw in (b'', b'[]', b'{"ok":1}', b'{"data":true}',
                    b' ' * (client.RESPONSE_LIMIT + 1)):
            with self.subTest(length=len(raw)), self.assertRaises(client.ClientError):
                client.decode_response(raw)

    def test_deep_json_is_controlled_error(self):
        with self.assertRaises(client.ClientError):
            client.decode_response(b'{"ok":true,"data":' + b'[' * 2000 + b'0' + b']' * 2000 + b'}')

    def test_refuse_root_and_bad_inputs_before_connecting(self):
        with mock.patch.object(client.socket, "socket") as connect:
            with mock.patch.object(client.os, "geteuid", return_value=0):
                with self.assertRaises(client.ClientError) as error:
                    client.request("/unused", 41002, "restart")
                self.assertEqual(error.exception.code, "root_client_refused")
            with mock.patch.object(client.os, "geteuid", return_value=41001):
                for path, uid, op in (("relative", 41002, "status"),
                                      ("/unused", 0, "status"),
                                      ("/unused", True, "status"),
                                      ("/unused", 41002, "sh -c bad")):
                    with self.assertRaises(client.ClientError):
                        client.request(path, uid, op)
            connect.assert_not_called()


@unittest.skipUnless(sys.platform == "darwin" and os.geteuid() != 0,
                     "real getpeereid tests need non-root macOS")
class SocketTests(unittest.TestCase):
    def exchange(self, payload, operation="status"):
        with LocalServer(lambda conn: conn.sendall(payload)) as server:
            result = client.request(server.path, os.geteuid(), operation)
        return result, server.received

    def test_real_peer_and_fixed_request_for_each_operation(self):
        for operation in client.OPERATIONS:
            result, received = self.exchange(b'{"ok":true,"data":{"pid":7}}', operation)
            self.assertTrue(result["ok"])
            self.assertEqual(json.loads(received), {"op": operation})

    def test_server_uid_mismatch_receives_no_request(self):
        with LocalServer(lambda conn: None) as server:
            with self.assertRaises(client.ClientError) as error:
                client.request(server.path, os.geteuid() + 1, "restart")
        self.assertEqual(server.received, b"")
        self.assertEqual(error.exception.code, "server_uid_mismatch")
        self.assertFalse(error.exception.outcome_unknown)

    def test_fragmented_response(self):
        def fragmented(conn):
            for chunk in (b'{"ok":', b'true,', b'"data":[]}', b'\n'):
                conn.sendall(chunk)
                time.sleep(0.005)
        with LocalServer(fragmented) as server:
            self.assertTrue(client.request(server.path, os.geteuid(), "status")["ok"])

    def test_response_limit_over_real_socket(self):
        with LocalServer(lambda conn: conn.sendall(b'x' * (client.RESPONSE_LIMIT + 1))) as server:
            with self.assertRaises(client.ClientError) as error:
                client.request(server.path, os.geteuid(), "logs")
        self.assertEqual(error.exception.code, "invalid_response_size")

    def test_timeout_is_total_even_if_bytes_keep_arriving(self):
        def slow(conn):
            for _ in range(20):
                conn.sendall(b' ')
                time.sleep(0.035)
        with LocalServer(slow) as server, mock.patch.object(client, "RESPONSE_TIMEOUT", 0.12):
            start = time.monotonic()
            with self.assertRaises(client.ClientError) as error:
                client.request(server.path, os.geteuid(), "restart")
            elapsed = time.monotonic() - start
        self.assertTrue(error.exception.outcome_unknown)
        self.assertLess(elapsed, 0.6)
        self.assertGreaterEqual(elapsed, 0.08)
        self.assertEqual(json.loads(server.received), {"op": "restart"})

    def test_invalid_restart_response_marks_unknown(self):
        with LocalServer(lambda conn: conn.sendall(b'{"ok":true,"ok":false}')) as server:
            with self.assertRaises(client.ClientError) as error:
                client.request(server.path, os.geteuid(), "restart")
        self.assertTrue(error.exception.outcome_unknown)

    def test_cli_exit_codes_use_server_boolean(self):
        for ok, expected in ((True, 0), (False, 1)):
            payload = json.dumps({"ok": ok}).encode()
            output = io.StringIO()
            with LocalServer(lambda conn: conn.sendall(payload)) as server:
                with contextlib.redirect_stdout(output):
                    actual = client.main(["--socket", server.path, "--server-uid", str(os.geteuid()), "--op", "status"])
            self.assertEqual(actual, expected)
            self.assertEqual(json.loads(output.getvalue()), {"ok": ok})

    def test_missing_socket_does_not_claim_restart_sent(self):
        with tempfile.TemporaryDirectory(prefix="rc.") as root:
            with self.assertRaises(client.ClientError) as error:
                client.request(os.path.join(root, "absent"), os.geteuid(), "restart")
        self.assertFalse(error.exception.outcome_unknown)


if __name__ == "__main__":
    unittest.main()
