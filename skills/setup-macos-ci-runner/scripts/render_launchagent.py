#!/usr/bin/env python3
"""Render a LaunchAgent to stdout; never inspect or modify the target paths."""

import argparse
import pathlib
import plistlib
import re
import sys


def clean_text(value, label):
    if not value or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError("{} must be nonempty and contain no control characters".format(label))
    return value


def absolute_path(value, label):
    clean_text(value, label)
    path = pathlib.PurePosixPath(value)
    if not path.is_absolute() or str(path) != value or ".." in path.parts:
        raise ValueError("{} must be a normalized absolute POSIX path".format(label))
    if value == "/":
        raise ValueError("{} must not be the filesystem root".format(label))
    return path


def build_plist(user, home, runner_root, service, tool_cache):
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]{0,63}", user) or user == "root":
        raise ValueError("user must be a non-root short account name")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,199}", service):
        raise ValueError("service must be a simple LaunchAgent label")
    if any(part in ("", "-", ".", "..") for part in service.split(".")):
        raise ValueError("service must have nonempty label components")
    home_path = absolute_path(home, "home")
    if ":" in home:
        raise ValueError("home must not contain a PATH separator")
    runner_path = absolute_path(runner_root, "runner-root")
    cache_path = absolute_path(tool_cache, "tool-cache")
    for label, path in (("runner-root", runner_path), ("tool-cache", cache_path)):
        if path == home_path or home_path not in path.parents:
            raise ValueError("{} must be a child of home".format(label))
    log_root = home_path / "Library" / "Logs" / service
    return {
        "Label": service,
        "UserName": user,
        "ProgramArguments": [str(runner_path / "runsvc.sh")],
        "WorkingDirectory": str(runner_path),
        "EnvironmentVariables": {
            "HOME": str(home_path),
            "USER": user,
            "LOGNAME": user,
            "PATH": str(home_path / "bin") + ":/usr/bin:/bin:/usr/sbin:/sbin",
            "AGENT_TOOLSDIRECTORY": str(cache_path),
            "ACTIONS_RUNNER_SVC": "1",
        },
        "RunAtLoad": True,
        "ProcessType": "Interactive",
        "SessionCreate": True,
        "StandardOutPath": str(log_root / "stdout.log"),
        "StandardErrorPath": str(log_root / "stderr.log"),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--user", required=True)
    parser.add_argument("--home", required=True)
    parser.add_argument("--runner-root", required=True)
    parser.add_argument("--service", required=True)
    parser.add_argument("--tool-cache", required=True)
    args = parser.parse_args(argv)
    try:
        result = build_plist(args.user, args.home, args.runner_root, args.service, args.tool_cache)
    except ValueError as error:
        parser.error(str(error))
    sys.stdout.buffer.write(plistlib.dumps(result, fmt=plistlib.FMT_XML, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
