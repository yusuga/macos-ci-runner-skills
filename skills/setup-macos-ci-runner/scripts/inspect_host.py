#!/usr/bin/env python3
"""Read a small macOS setup allowlist. No sudo, secrets, directory or environment dumps."""

import argparse
import json
import os
import platform
import pwd
import re
import stat
import subprocess
import sys


class InputError(ValueError):
    pass


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        raise InputError("invalid_arguments")


def unknown(reason):
    return {"state": "unknown", "reason": reason}


def known(value):
    return {"state": "known", "value": value}


def command_output(command):
    """Run only a caller-supplied hardcoded read command; never include stderr."""
    try:
        result = subprocess.run(command, shell=False, capture_output=True, timeout=15, check=False)
    except subprocess.TimeoutExpired:
        return unknown("timeout")
    except PermissionError:
        return unknown("permission_denied")
    except FileNotFoundError:
        return unknown("command_unavailable")
    except OSError:
        return unknown("command_failed")
    if result.returncode != 0:
        # Classify only; do not disclose even a portion of stderr.
        denied = b"permission denied" in result.stderr.lower() or b"operation not permitted" in result.stderr.lower()
        return unknown("permission_denied" if denied else "command_failed")
    if not result.stdout or len(result.stdout) > 16384:
        return unknown("unexpected_output")
    try:
        value = result.stdout.decode("utf-8").strip()
    except UnicodeError:
        return unknown("unexpected_output")
    if not value or any(ord(char) < 32 and char not in "\n\t" or ord(char) == 127 for char in value):
        return unknown("unexpected_output")
    return known(value)


def home_stat(path):
    if not isinstance(path, str) or not path.startswith("/") or any(ord(char) < 32 or ord(char) == 127 for char in path):
        return unknown("invalid_home_path")
    try:
        link_info = os.lstat(path)
        info = os.stat(path)
    except PermissionError:
        return unknown("permission_denied")
    except FileNotFoundError:
        return unknown("path_unavailable")
    except OSError:
        return unknown("stat_failed")
    return known({"path": path, "uid": info.st_uid, "gid": info.st_gid,
                  "mode": format(stat.S_IMODE(info.st_mode), "04o"),
                  "is_directory": stat.S_ISDIR(info.st_mode),
                  "is_symlink": stat.S_ISLNK(link_info.st_mode)})


def inspect_ci_user(user):
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]{0,63}", user) or user == "root":
        raise InputError("invalid_ci_user")
    result = {"name": user, "uid": command_output(["/usr/bin/id", "-u", user])}
    fields = {}
    for field in ("UniqueID", "PrimaryGroupID", "NFSHomeDirectory", "UserShell"):
        output = command_output(["/usr/bin/dscl", ".", "-read", "/Users/" + user, field])
        if output["state"] == "known":
            prefix = field + ": "
            value = output["value"]
            if not value.startswith(prefix) or "\n" in value:
                output = unknown("unexpected_output")
            else:
                output = known(value[len(prefix):])
        fields[field] = output
    result["directory_fields"] = fields
    home = fields["NFSHomeDirectory"]
    result["home_stat"] = home_stat(home["value"]) if home["state"] == "known" else unknown("home_unknown")
    return result


def inspect_host(ci_user=None):
    # Refuse before reading system state or launching even an allowlisted command.
    if os.geteuid() == 0 or any(os.environ.get(key) for key in ("SUDO_UID", "SUDO_USER", "SUDO_COMMAND")):
        return {"state": "unknown", "reason": "run_as_non_root_without_sudo"}, 2
    if ci_user is not None and (not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]{0,63}", ci_user) or ci_user == "root"):
        raise InputError("invalid_ci_user")
    result = {
        "os": {"system": platform.system(), "release": platform.release(),
               "macos_version": platform.mac_ver()[0]},
        "architecture": platform.machine(),
        "identity": {"uid": os.getuid(), "effective_uid": os.geteuid(), "gid": os.getgid(),
                     "name": command_output(["/usr/bin/id", "-un"])},
    }
    try:
        result["home_stat"] = home_stat(pwd.getpwuid(os.getuid()).pw_dir)
    except (KeyError, OSError):
        result["home_stat"] = unknown("home_unknown")
    result["power"] = {
        key: command_output(["/usr/bin/pmset", "-g", key]) for key in ("custom", "cap", "batt")
    }
    result["developer_tools_security"] = command_output(["/usr/sbin/DevToolsSecurity", "-status"])
    result["xcode_select"] = command_output(["/usr/bin/xcode-select", "-p"])
    result["xcode_version"] = command_output(["/usr/bin/xcodebuild", "-version"])
    if ci_user is not None:
        result["ci_user"] = inspect_ci_user(ci_user)
    return result, 0


def main(argv=None):
    parser = JsonArgumentParser(description=__doc__)
    parser.add_argument("--ci-user", help="optional existing non-root short account name")
    try:
        args = parser.parse_args(argv)
        result, code = inspect_host(args.ci_user)
    except InputError as error:
        result, code = unknown(str(error)), 2
    print(json.dumps(result, ensure_ascii=True, sort_keys=True))
    return code


if __name__ == "__main__":
    sys.exit(main())
