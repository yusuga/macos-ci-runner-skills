#!/usr/bin/env python3
"""Unit and mocked subprocess tests; no API calls, OS changes, or target-path writes.

Run with PYTHONDONTWRITEBYTECODE=1. These tests need no temporary files; callers
that add temporary output should supply TMPDIR within their own work directory.
"""

import sys

sys.dont_write_bytecode = True

import contextlib
import copy
import importlib.util
import io
import json
import os
import pathlib
import plistlib
import subprocess
import unittest
from unittest import mock


def load_module(name):
    spec = importlib.util.spec_from_file_location(name, pathlib.Path(__file__).with_name(name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check_runner = load_module("check_runner")
render_launchagent = load_module("render_launchagent")
inspect_host = load_module("inspect_host")


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.data = {"id": 51, "name": "build-mac", "os": "osx", "status": "online", "busy": False,
                     "labels": [{"name": "self-hosted"}, {"name": "macOS"}, {"name": "arm64"}],
                     "secret_unexpected_field": "SENSITIVE_API_DATA"}

    def evaluate(self, data=None, labels=None):
        return check_runner.evaluate_runner(self.data if data is None else data, 51, "build-mac",
                                            ["macOS", "arm64"] if labels is None else labels)

    def test_online_idle_exact_identity_and_allowlist(self):
        result, code = self.evaluate()
        self.assertEqual(code, 0)
        self.assertIs(result["ready"], True)
        self.assertEqual(set(result), {"id", "name", "os", "status", "busy", "labels", "ready", "reason"})
        self.assertNotIn("SENSITIVE_API_DATA", json.dumps(result))

    def test_offline_and_busy_are_wait_conditions(self):
        for field, value, reason in (("status", "offline", "offline"), ("busy", True, "busy")):
            with self.subTest(field=field):
                data = copy.deepcopy(self.data)
                data[field] = value
                result, code = self.evaluate(data)
                self.assertEqual((code, result["ready"], result["reason"]), (1, False, reason))

    def test_github_macos_platform_spelling(self):
        for platform_name in ("macOS", "osx"):
            with self.subTest(platform_name=platform_name):
                data = copy.deepcopy(self.data)
                data["os"] = platform_name
                result, code = self.evaluate(data)
                self.assertEqual((code, result["ready"]), (0, True))

    def test_identity_mismatch_is_error_even_when_offline(self):
        for field, value, reason in (("id", 52, "id_mismatch"), ("name", "another", "name_mismatch"),
                                     ("os", "linux", "os_mismatch"), ("labels", [], "labels_mismatch")):
            with self.subTest(field=field):
                data = copy.deepcopy(self.data)
                data.update({field: value, "status": "offline"})
                result, code = self.evaluate(data)
                self.assertEqual((code, result["reason"]), (2, reason))

    def test_malformed_schema_does_not_leak_response(self):
        invalid = [None, [], {"token": "SENSITIVE_API_DATA"}]
        for field, value in (("id", True), ("busy", 0), ("busy", "false"), ("status", "unknown"),
                             ("labels", ["macOS"]), ("labels", [{"name": "bad\nlabel"}]),
                             ("name", "bad\nname"), ("os", None)):
            data = copy.deepcopy(self.data)
            data[field] = value
            invalid.append(data)
        for data in invalid:
            with self.subTest(data_type=type(data).__name__):
                result, code = check_runner.evaluate_runner(data, 51, "build-mac", ["macOS", "arm64"])
                self.assertEqual((result, code), ({"ready": False, "reason": "invalid_response"}, 2))

    def test_gh_uses_exact_get_endpoint_and_host(self):
        completed = subprocess.CompletedProcess([], 0, json.dumps(self.data).encode(), b"SENSITIVE_STDERR")
        with mock.patch.object(check_runner.shutil, "which", return_value="/opt/homebrew/bin/gh"), \
                mock.patch.object(check_runner.subprocess, "run", return_value=completed) as run:
            result, code = check_runner.check("github.internal.example:8443", "team/repo", 51, "build-mac", ["macOS"])
        self.assertEqual(code, 0)
        run.assert_called_once_with(
            ["/opt/homebrew/bin/gh", "api", "--hostname", "github.internal.example:8443", "--method", "GET",
             "repos/team/repo/actions/runners/51"],
            shell=False, capture_output=True, timeout=30, check=False)
        self.assertNotIn("SENSITIVE_STDERR", json.dumps(result))

    def test_api_failure_timeout_and_invalid_json_do_not_leak(self):
        cases = [
            (subprocess.CompletedProcess([], 1, b"SENSITIVE_STDOUT", b"SENSITIVE_STDERR"), "api_failed"),
            (subprocess.CompletedProcess([], 0, b"SENSITIVE_INVALID_JSON", b""), "invalid_response"),
            (subprocess.CompletedProcess([], 0, b"\xff", b""), "invalid_response"),
            (subprocess.TimeoutExpired("gh", 30, output=b"SENSITIVE_OUTPUT", stderr=b"SENSITIVE_STDERR"), "api_timeout"),
            (PermissionError("SENSITIVE_PATH"), "api_unavailable"),
        ]
        for value, reason in cases:
            kwargs = {"side_effect": value} if isinstance(value, Exception) else {"return_value": value}
            with self.subTest(reason=reason), \
                    mock.patch.object(check_runner.shutil, "which", return_value="/usr/bin/gh"), \
                    mock.patch.object(check_runner.subprocess, "run", **kwargs):
                result, code = check_runner.check("github.com", "team/repo", 51, "build-mac", [])
                self.assertEqual((result, code), ({"ready": False, "reason": reason}, 2))
                self.assertNotIn("SENSITIVE", json.dumps(result))

    def test_invalid_endpoint_input_never_runs_gh(self):
        cases = [("https://github.com", "team/repo", 51), ("github.com/x", "team/repo", 51),
                 ("--hostname=evil", "team/repo", 51), ("good..example", "team/repo", 51),
                 ("github.com:99999", "team/repo", 51), ("github.com", "team/repo?x=1", 51),
                 ("github.com", "team/../repo", 51), ("github.com", "team/repo", 0),
                 ("github.com\n", "team/repo", 51)]
        with mock.patch.object(check_runner.subprocess, "run") as run:
            for host, repo, identifier in cases:
                with self.subTest(host=host, repo=repo, identifier=identifier):
                    with self.assertRaises(check_runner.InputError):
                        check_runner.check(host, repo, identifier, "build-mac", [])
            run.assert_not_called()

    def test_missing_gh_and_cli_argument_errors(self):
        with mock.patch.object(check_runner.shutil, "which", return_value=None):
            self.assertEqual(check_runner.check("github.com", "team/repo", 51, "build-mac", []),
                             ({"ready": False, "reason": "gh_unavailable"}, 2))
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            self.assertEqual(check_runner.main(["--runner-id", "SENSITIVE_BAD_INPUT"]), 2)
        self.assertEqual(json.loads(stdout.getvalue()), {"ready": False, "reason": "invalid_arguments"})


class LaunchAgentTests(unittest.TestCase):
    def build(self, **overrides):
        args = dict(user="ci_build", home="/Users/CI & Build", runner_root="/Users/CI & Build/runners/project-one",
                    service="local.actions.project-one", tool_cache="/Users/CI & Build/cache/tools")
        args.update(overrides)
        return render_launchagent.build_plist(**args)

    def test_plist_roundtrip_and_xml_escaping(self):
        expected = self.build()
        document = plistlib.dumps(expected, fmt=plistlib.FMT_XML)
        self.assertIn(b"CI &amp; Build", document)
        actual = plistlib.loads(document)
        self.assertEqual(actual, expected)
        self.assertEqual(actual["ProgramArguments"], ["/Users/CI & Build/runners/project-one/runsvc.sh"])
        self.assertEqual(actual["EnvironmentVariables"], {
            "HOME": "/Users/CI & Build", "USER": "ci_build", "LOGNAME": "ci_build",
            "PATH": "/Users/CI & Build/bin:/usr/bin:/bin:/usr/sbin:/sbin",
            "AGENT_TOOLSDIRECTORY": "/Users/CI & Build/cache/tools", "ACTIONS_RUNNER_SVC": "1"})
        self.assertEqual(actual["UserName"], "ci_build")
        self.assertEqual(actual["WorkingDirectory"], "/Users/CI & Build/runners/project-one")
        self.assertIs(actual["RunAtLoad"], True)
        self.assertIs(actual["SessionCreate"], True)
        self.assertEqual(actual["ProcessType"], "Interactive")
        self.assertEqual(actual["StandardOutPath"], "/Users/CI & Build/Library/Logs/local.actions.project-one/stdout.log")
        self.assertEqual(actual["StandardErrorPath"], "/Users/CI & Build/Library/Logs/local.actions.project-one/stderr.log")

    def test_other_mac_home_cache_and_nonexistent_paths_are_supported(self):
        with mock.patch.object(os.path, "exists", side_effect=AssertionError("must not inspect paths")):
            plist = self.build(user="worker2", home="/Volumes/CI Homes/worker2",
                               runner_root="/Volumes/CI Homes/worker2/runner-B",
                               tool_cache="/Volumes/CI Homes/worker2/custom-cache")
        self.assertEqual(plist["EnvironmentVariables"]["HOME"], "/Volumes/CI Homes/worker2")
        self.assertEqual(plist["EnvironmentVariables"]["AGENT_TOOLSDIRECTORY"], "/Volumes/CI Homes/worker2/custom-cache")

    def test_invalid_identity_and_paths_are_rejected(self):
        cases = [dict(user="root"), dict(user="bad\nuser"), dict(service="../launchagent"),
                 dict(service="local..actions"), dict(service="bad\nlabel"),
                 dict(home="/"), dict(home="/Users/build:/tmp/other"), dict(home="relative"), dict(home="/Users/build/.."),
                 dict(runner_root="/Users/CI & Build"), dict(tool_cache="/Users/CI & Build"),
                 dict(runner_root="/Users/CI & Builder/runner"), dict(tool_cache="/opt/cache"),
                 dict(runner_root="/Users/CI & Build/../other/runner"),
                 dict(runner_root="/Users/CI & Build//runner"),
                 dict(tool_cache="/Users/CI & Build/cache\nsecret")]
        for args in cases:
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.build(**args)


class HostInspectionTests(unittest.TestCase):
    def test_timeout_permission_absent_and_failure_are_unknown(self):
        cases = [(subprocess.TimeoutExpired("allowed", 15), "timeout"),
                 (PermissionError("SENSITIVE_PATH"), "permission_denied"),
                 (FileNotFoundError("SENSITIVE_PATH"), "command_unavailable"),
                 (subprocess.CompletedProcess([], 1, b"SENSITIVE", b"Permission denied: SENSITIVE"), "permission_denied"),
                 (subprocess.CompletedProcess([], 1, b"SENSITIVE", b"SENSITIVE"), "command_failed")]
        for value, reason in cases:
            kwargs = {"side_effect": value} if isinstance(value, Exception) else {"return_value": value}
            with self.subTest(reason=reason), mock.patch.object(inspect_host.subprocess, "run", **kwargs):
                self.assertEqual(inspect_host.command_output(["/usr/bin/pmset", "-g", "batt"]),
                                 {"state": "unknown", "reason": reason})

    def test_refuse_root_or_sudo_before_commands(self):
        for uid, environment in ((0, {}), (41001, {"SUDO_UID": "41001"})):
            with self.subTest(uid=uid), mock.patch.object(inspect_host.os, "geteuid", return_value=uid), \
                    mock.patch.dict(os.environ, environment, clear=True), \
                    mock.patch.object(inspect_host.subprocess, "run") as run:
                result, code = inspect_host.inspect_host()
                self.assertEqual((code, result["reason"]), (2, "run_as_non_root_without_sudo"))
                run.assert_not_called()

    def test_host_command_allowlist_and_no_environment_dump(self):
        with mock.patch.object(inspect_host.os, "geteuid", return_value=41001), \
                mock.patch.dict(os.environ, {"SECRET_ENV": "SENSITIVE"}, clear=True), \
                mock.patch.object(inspect_host, "home_stat", return_value={"state": "unknown", "reason": "fixture"}), \
                mock.patch.object(inspect_host, "command_output", return_value={"state": "known", "value": "fixture"}) as command:
            result, code = inspect_host.inspect_host()
        self.assertEqual(code, 0)
        self.assertEqual(command.call_args_list, [
            mock.call(["/usr/bin/id", "-un"]), mock.call(["/usr/bin/pmset", "-g", "custom"]),
            mock.call(["/usr/bin/pmset", "-g", "cap"]), mock.call(["/usr/bin/pmset", "-g", "batt"]),
            mock.call(["/usr/sbin/DevToolsSecurity", "-status"]), mock.call(["/usr/bin/xcode-select", "-p"]),
            mock.call(["/usr/bin/xcodebuild", "-version"])])
        self.assertNotIn("SENSITIVE", json.dumps(result))
        self.assertNotIn("ci_user", result)

    def test_ci_user_reads_only_requested_basic_fields_and_home_stat(self):
        fixtures = {"UniqueID": "41002", "PrimaryGroupID": "20", "NFSHomeDirectory": "/Users/ci_build", "UserShell": "/bin/zsh"}

        def output(command):
            if command[:2] == ["/usr/bin/id", "-u"]:
                return inspect_host.known("41002")
            field = command[-1]
            return inspect_host.known(field + ": " + fixtures[field])

        with mock.patch.object(inspect_host, "command_output", side_effect=output) as command, \
                mock.patch.object(inspect_host, "home_stat", return_value=inspect_host.known({"uid": 41002})) as home:
            result = inspect_host.inspect_ci_user("ci_build")
        self.assertEqual(command.call_args_list, [mock.call(["/usr/bin/id", "-u", "ci_build"])] + [
            mock.call(["/usr/bin/dscl", ".", "-read", "/Users/ci_build", field]) for field in fixtures])
        home.assert_called_once_with("/Users/ci_build")
        self.assertEqual(set(result["directory_fields"]), set(fixtures))
        with self.assertRaises(inspect_host.InputError):
            inspect_host.inspect_ci_user("ci_build\nOther")

    def test_home_stat_permission_is_unknown(self):
        with mock.patch.object(inspect_host.os, "lstat", side_effect=PermissionError("SENSITIVE_PATH")):
            self.assertEqual(inspect_host.home_stat("/Users/ci_build"), inspect_host.unknown("permission_denied"))

    def test_help_has_no_inspection_side_effect(self):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout), mock.patch.object(inspect_host, "inspect_host") as inspect:
            with self.assertRaises(SystemExit) as result:
                inspect_host.main(["--help"])
        self.assertEqual(result.exception.code, 0)
        inspect.assert_not_called()
        self.assertIn("--ci-user", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
