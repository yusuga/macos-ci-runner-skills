#!/usr/bin/env python3
"""Mocked session inspection tests. No native APIs, commands or OS changes.

Run with PYTHONDONTWRITEBYTECODE=1. No temporary output is needed.
"""

import sys

sys.dont_write_bytecode = True

import contextlib
import ctypes
import importlib.util
import io
import json
import os
import pathlib
import subprocess
import types
import unittest
from unittest import mock


spec = importlib.util.spec_from_file_location(
    "inspect_session", pathlib.Path(__file__).with_name("inspect_session.py"))
session = importlib.util.module_from_spec(spec)
spec.loader.exec_module(session)


class StatusTests(unittest.TestCase):
    def test_only_known_native_lines_are_parsed(self):
        cases = [
            ("screenLock is off", {"kind": "off"}),
            ("screenLock delay is immediate", {"kind": "immediate", "delaySeconds": 0}),
            ("screenLock delay is 7 seconds", {"kind": "delay", "delaySeconds": 7}),
            ("screenLock delay is 2400 seconds", {"kind": "delay", "delaySeconds": 2400}),
        ]
        for line, reported in cases:
            for prefix in ("", "2001-02-03 04:05:06.789 sysadminctl[12345:6789] "):
                for stream in ("stdout", "stderr"):
                    with self.subTest(line=line, prefix=prefix, stream=stream):
                        raw = ((prefix + line + "\n").encode() if stream == "stdout" else b"",
                               (prefix + line + "\n").encode() if stream == "stderr" else b"")
                        self.assertEqual(session.parse_screen_lock(*raw, 0),
                                         {"state": "known", "exitCode": 0,
                                          "line": line, "reported": reported})

    def test_unknown_multiple_contradictory_and_error_outputs_stay_unknown(self):
        cases = [
            (b"", b"", 0),
            (b"screenLock delay is -1 seconds", b"", 0),
            (b"screenLock delay is 7.0 seconds", b"", 0),
            (b"screenLock delay is 07 seconds", b"", 0),
            (b"screenLock delay is 1 second", b"", 0),
            (b"screenLock is off trailing-secret", b"", 0),
            (b"\xff", b"", 0),
            (b"screenLock is off\nscreenLock is off", b"", 0),
            (b"screenLock is off", b"screenLock delay is immediate", 0),
            (b"screenLock is off", b"error: SENSITIVE_STDERR", 0),
            (b"SENSITIVE_STDOUT", b"screenLock delay is immediate", 0),
            (b"screenLock delay is immediate", b"", 1),
            (b"", b"screenLock is off", 13),
            (b"2001-02-03 04:05:06.789 evil[123:4] screenLock is off", b"", 0),
        ]
        for stdout, stderr, code in cases:
            with self.subTest(stdout=stdout, stderr=stderr, code=code):
                result = session.parse_screen_lock(stdout, stderr, code)
                self.assertEqual(result["state"], "unknown")
                self.assertNotIn("line", result)
                self.assertNotIn("reported", result)
                self.assertEqual(result["exitCode"], code)
                self.assertNotIn("SENSITIVE", json.dumps(result))

    def test_manager_uid_accepts_only_stdout_number(self):
        self.assertEqual(session.parse_manager_uid(b"41002\n", b"", 0),
                         {"state": "known", "exitCode": 0, "uid": 41002})
        for stdout, stderr, code in ((b"41002", b"SENSITIVE", 0), (b"", b"41002", 0),
                                     (b"41002\n41001", b"", 0), (b"41002", b"", 1),
                                     (b"not-an-id", b"", 0), (b"\xff", b"", 0)):
            with self.subTest(stdout=stdout, stderr=stderr, code=code):
                result = session.parse_manager_uid(stdout, stderr, code)
                self.assertEqual(result["state"], "unknown")
                self.assertNotIn("uid", result)
                self.assertNotIn("SENSITIVE", json.dumps(result))


class ApiTests(unittest.TestCase):
    def test_failed_apis_do_not_expose_zero_initialized_ids(self):
        for function, symbol, invalid_fields in (
                (session.read_audit_session, "getaudit_addr", ("auid", "asid", "flags")),
                (session.read_security_session, "SessionGetInfo", ("id", "flags"))):
            library = types.SimpleNamespace(**{symbol: mock.Mock(return_value=-1)})
            with self.subTest(symbol=symbol), mock.patch.object(session.ctypes, "CDLL", return_value=library):
                result = function()
                self.assertEqual(result, {"state": "unknown", "reason": "api_failed", "rc": -1})
                for field in invalid_fields:
                    self.assertNotIn(field, result)

    def test_missing_library_or_symbol_is_unknown(self):
        for function in (session.read_audit_session, session.read_security_session):
            for setup in ({"side_effect": OSError("SENSITIVE_PATH")},
                          {"return_value": types.SimpleNamespace()}):
                with self.subTest(function=function.__name__, setup=setup), \
                        mock.patch.object(session.ctypes, "CDLL", **setup):
                    result = function()
                    self.assertEqual(result, {"state": "unknown", "reason": "api_unavailable"})
                    self.assertNotIn("SENSITIVE", json.dumps(result))

    def test_successful_apis_emit_actual_values_with_explicit_signatures(self):
        def audit_call(pointer, size):
            self.assertEqual(size, ctypes.sizeof(session.AuditInfo))
            info = ctypes.cast(pointer, ctypes.POINTER(session.AuditInfo)).contents
            info.auid, info.asid, info.flags = 41002, 3102, 48
            return 0

        audit = mock.Mock(side_effect=audit_call)
        with mock.patch.object(session.ctypes, "CDLL", return_value=types.SimpleNamespace(getaudit_addr=audit)):
            self.assertEqual(session.read_audit_session(),
                             {"state": "known", "rc": 0, "auid": 41002, "asid": 3102, "flags": 48})
        self.assertEqual(audit.restype, ctypes.c_int)
        self.assertEqual(audit.argtypes, [ctypes.POINTER(session.AuditInfo), ctypes.c_int])

        def security_call(caller, identifier, flags):
            self.assertEqual(caller.value, 0xffffffff)
            ctypes.cast(identifier, ctypes.POINTER(ctypes.c_uint32)).contents.value = 3102
            ctypes.cast(flags, ctypes.POINTER(ctypes.c_uint32)).contents.value = 48
            return 0

        security = mock.Mock(side_effect=security_call)
        with mock.patch.object(session.ctypes, "CDLL", return_value=types.SimpleNamespace(SessionGetInfo=security)):
            self.assertEqual(session.read_security_session(),
                             {"state": "known", "rc": 0, "id": 3102, "flags": 48})
        self.assertEqual(security.restype, ctypes.c_int32)


class SessionTests(unittest.TestCase):
    def inspect_fixture(self, uid=41002, euid=41002, auid=41002, asid=3102,
                        manager=41002, status=b"screenLock delay is 7 seconds", expected_user=None):
        def command(argv):
            if tuple(argv) == session.ALLOWED_COMMANDS[0]:
                return subprocess.CompletedProcess(argv, 0, str(manager).encode(), b"")
            return subprocess.CompletedProcess(argv, 0, b"", status)

        with mock.patch.object(session.os, "getuid", return_value=uid), \
                mock.patch.object(session.os, "geteuid", return_value=euid), \
                mock.patch.object(session.platform, "system", return_value="Darwin"), \
                mock.patch.dict(os.environ, {"HOME": "/Users/build-fixture", "SECRET_ENV": "SENSITIVE_ENV"}, clear=True), \
                mock.patch.object(session, "read_audit_session", return_value={"state": "known", "auid": auid, "asid": asid}), \
                mock.patch.object(session, "read_security_session", return_value={"state": "known", "id": asid}), \
                mock.patch.object(session, "run_command", side_effect=command), \
                mock.patch.object(session.pwd, "getpwnam", return_value=types.SimpleNamespace(pw_uid=41002)):
            return session.inspect_session(expected_user)

    def test_four_simulated_contexts_remain_distinct_and_never_verify_target(self):
        # Simulate admin, UID-only, asuser+sudo, and asuser+dropuid.
        contexts = [(41001, 41001, 3101, 41001, b"screenLock delay is immediate"),
                    (41002, 41001, 3101, 41001, b"screenLock delay is immediate"),
                    (41002, 41002, 3102, 41002, b"screenLock delay is 7 seconds"),
                    (41002, 41002, 3102, 41002, b"screenLock delay is 7 seconds")]
        for uid, auid, asid, manager, status in contexts:
            with self.subTest(uid=uid, auid=auid, asid=asid):
                result, code = self.inspect_fixture(uid=uid, euid=uid, auid=auid, asid=asid,
                                                    manager=manager, status=status)
                self.assertEqual(code, 0)
                self.assertEqual(result["identity"]["uid"], uid)
                self.assertEqual(result["audit"]["auid"], auid)
                self.assertEqual(result["audit"]["asid"], asid)
                self.assertEqual(result["securitySession"]["id"], asid)
                self.assertEqual(result["managerUID"]["uid"], manager)
                self.assertIs(result["targetVerified"], False)
                self.assertEqual(result["actualLock"], "unknown")
                self.assertNotIn("SENSITIVE", json.dumps(result))
                self.assertNotIn("ready", result)

    def test_exit_zero_immediate_does_not_prove_missing_preference_or_target(self):
        for auid, manager in ((41001, 41001), (41002, 41002)):
            result, code = self.inspect_fixture(auid=auid, manager=manager,
                                                status=b"screenLock delay is immediate", expected_user="build-fixture")
            self.assertEqual(code, 0)
            self.assertEqual(result["screenLock"]["reported"]["kind"], "immediate")
            self.assertIs(result["targetVerified"], False)
            self.assertEqual(result["actualLock"], "unknown")

    def test_refuse_root_or_expected_user_mismatch_before_probes(self):
        for uid, euid, expected, reason in (
                (0, 41002, None, "run_as_non_root"), (41002, 0, None, "run_as_non_root"),
                (41001, 41001, "build-fixture", "expected_user_mismatch"),
                (41002, 41001, "build-fixture", "expected_user_mismatch")):
            with self.subTest(uid=uid, euid=euid), \
                    mock.patch.object(session.os, "getuid", return_value=uid), \
                    mock.patch.object(session.os, "geteuid", return_value=euid), \
                    mock.patch.object(session.pwd, "getpwnam", return_value=types.SimpleNamespace(pw_uid=41002)), \
                    mock.patch.object(session.ctypes, "CDLL") as library, \
                    mock.patch.object(session.subprocess, "run") as run:
                result, code = session.inspect_session(expected)
                self.assertEqual((code, result["reason"]), (2, reason))
                library.assert_not_called()
                run.assert_not_called()

    def test_missing_expected_user_or_wrong_platform_never_calls_commands(self):
        for account_error, system, expected, reason in (
                (KeyError("SENSITIVE"), "Darwin", "build-fixture", "expected_user_unavailable"),
                (None, "Linux", None, "macos_required")):
            with self.subTest(reason=reason), \
                    mock.patch.object(session.os, "getuid", return_value=41002), \
                    mock.patch.object(session.os, "geteuid", return_value=41002), \
                    mock.patch.object(session.platform, "system", return_value=system), \
                    mock.patch.object(session.pwd, "getpwnam", side_effect=account_error), \
                    mock.patch.object(session.ctypes, "CDLL") as library, \
                    mock.patch.object(session.subprocess, "run") as run:
                result, code = session.inspect_session(expected)
                self.assertEqual((code, result["reason"]), (2, reason))
                library.assert_not_called()
                run.assert_not_called()

    def test_only_allowed_argv_reaches_subprocess(self):
        with mock.patch.object(session.subprocess, "run", return_value=object()) as run:
            for argv in session.ALLOWED_COMMANDS:
                session.run_command(argv)
            self.assertEqual(run.call_args_list, [
                mock.call(list(argv), shell=False, capture_output=True, timeout=15, check=False)
                for argv in session.ALLOWED_COMMANDS])
            with self.assertRaises(session.InputError):
                session.run_command(["/usr/sbin/sysadminctl", "-screenLock", "off"])
            self.assertEqual(run.call_count, 2)

    def test_timeout_missing_and_errors_do_not_leak_partial_output(self):
        for error, reason in ((subprocess.TimeoutExpired("allowed", 15, output=b"SENSITIVE_STDOUT",
                                                        stderr=b"SENSITIVE_STDERR"), "timeout"),
                              (FileNotFoundError("SENSITIVE_PATH"), "command_unavailable"),
                              (PermissionError("SENSITIVE_PATH"), "permission_denied"),
                              (OSError("SENSITIVE_PATH"), "command_failed")):
            with self.subTest(reason=reason), mock.patch.object(session.subprocess, "run", side_effect=error):
                result = session.collect_command(session.ALLOWED_COMMANDS[1], session.parse_screen_lock)
                self.assertEqual(result, {"state": "unknown", "reason": reason})
                self.assertNotIn("SENSITIVE", json.dumps(result))

    def test_cli_is_json_only_and_help_does_not_inspect(self):
        for argv, expected_code, expected_reason in ((["--help"], 0, None),
                                                      (["--unknown", "SENSITIVE_ARGUMENT"], 2, "invalid_arguments")):
            stdout, stderr = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr), \
                    mock.patch.object(session, "inspect_session") as inspect:
                self.assertEqual(session.main(argv), expected_code)
                inspect.assert_not_called()
            result = json.loads(stdout.getvalue())
            if expected_reason is not None:
                self.assertEqual(result["reason"], expected_reason)
            self.assertEqual(stderr.getvalue(), "")
            self.assertNotIn("SENSITIVE", json.dumps(result))


if __name__ == "__main__":
    unittest.main()
