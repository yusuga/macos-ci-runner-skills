#!/usr/bin/env python3
"""Read one repository runner through administrator-authenticated gh; emit safe JSON."""

import argparse
import json
import re
import shutil
import subprocess
import sys


class InputError(ValueError):
    pass


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        raise InputError("invalid_arguments")


def safe_text(value, limit=256):
    return (isinstance(value, str) and 0 < len(value) <= limit
            and not any(ord(char) < 32 or ord(char) == 127 for char in value))


def validate_inputs(host, repo, runner_id, expected_name, expected_labels):
    # No URL, path, query, option, userinfo or percent-encoded endpoint syntax.
    if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?(?::[0-9]{1,5})?", host):
        raise InputError("invalid_host")
    hostname, separator, port = host.partition(":")
    if any(not part or len(part) > 63 or part.startswith("-") or part.endswith("-")
           for part in hostname.split(".")):
        raise InputError("invalid_host")
    if separator and not 1 <= int(port) <= 65535:
        raise InputError("invalid_host")
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}/[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}", repo):
        raise InputError("invalid_repo")
    if isinstance(runner_id, bool) or not isinstance(runner_id, int) or runner_id <= 0:
        raise InputError("invalid_runner_id")
    if not safe_text(expected_name) or any(not safe_text(label) for label in expected_labels):
        raise InputError("invalid_expected_identity")


def evaluate_runner(data, runner_id, expected_name, expected_labels):
    """Return (allowlisted result, exit code) without exposing an API response."""
    failure = {"ready": False, "reason": "invalid_response"}
    if not isinstance(data, dict):
        return failure, 2
    if (type(data.get("id")) is not int or data["id"] <= 0
            or not safe_text(data.get("name")) or data.get("status") not in ("online", "offline")
            or type(data.get("busy")) is not bool or not safe_text(data.get("os"), 32)
            or not isinstance(data.get("labels"), list) or len(data["labels"]) > 256):
        return failure, 2
    labels = []
    for label in data["labels"]:
        if not isinstance(label, dict) or not safe_text(label.get("name")):
            return failure, 2
        labels.append(label["name"])
    result = {key: data[key] for key in ("id", "name", "status", "busy", "os")}
    result["labels"] = labels
    result["ready"] = False
    checks = (
        (data["id"] == runner_id, "id_mismatch"),
        (data["name"] == expected_name, "name_mismatch"),
        (data["os"].lower() in ("osx", "macos"), "os_mismatch"),
        (set(expected_labels).issubset(labels), "labels_mismatch"),
    )
    for matches, reason in checks:
        if not matches:
            result["reason"] = reason
            return result, 2
    if data["status"] != "online":
        result["reason"] = "offline"
        return result, 1
    if data["busy"] is not False:
        result["reason"] = "busy"
        return result, 1
    result.update(ready=True, reason="ready")
    return result, 0


def check(host, repo, runner_id, expected_name, expected_labels):
    validate_inputs(host, repo, runner_id, expected_name, expected_labels)
    gh = shutil.which("gh")
    if gh is None:
        return {"ready": False, "reason": "gh_unavailable"}, 2
    command = [gh, "api", "--hostname", host, "--method", "GET",
               "repos/{}/actions/runners/{}".format(repo, runner_id)]
    try:
        completed = subprocess.run(command, shell=False, capture_output=True, timeout=30, check=False)
    except subprocess.TimeoutExpired:
        return {"ready": False, "reason": "api_timeout"}, 2
    except OSError:
        return {"ready": False, "reason": "api_unavailable"}, 2
    if completed.returncode != 0:
        return {"ready": False, "reason": "api_failed"}, 2
    if len(completed.stdout) > 1024 * 1024:
        return {"ready": False, "reason": "invalid_response"}, 2
    try:
        data = json.loads(completed.stdout)
    except (ValueError, UnicodeError):
        return {"ready": False, "reason": "invalid_response"}, 2
    return evaluate_runner(data, runner_id, expected_name, expected_labels)


def main(argv=None):
    parser = JsonArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--runner-id", required=True, type=int)
    parser.add_argument("--expected-name", required=True)
    parser.add_argument("--expected-label", action="append", default=[])
    try:
        args = parser.parse_args(argv)
        result, code = check(args.host, args.repo, args.runner_id, args.expected_name, args.expected_label)
    except InputError as error:
        result, code = {"ready": False, "reason": str(error)}, 2
    print(json.dumps(result, ensure_ascii=True, sort_keys=True))
    return code


if __name__ == "__main__":
    sys.exit(main())
