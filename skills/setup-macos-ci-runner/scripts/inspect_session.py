#!/usr/bin/env python3
"""Read the calling macOS session without changing its identity or settings.

Python 3.9+ and the standard library only. A parsed sysadminctl response is a
report from this process context; it never verifies a user's GUI lock setting.
"""

import argparse
import ctypes
import json
import os
import platform
import pwd
import re
import subprocess
import sys


ALLOWED_COMMANDS = (
    ("/bin/launchctl", "manageruid"),
    ("/usr/sbin/sysadminctl", "-screenLock", "status"),
)
PREFIX = re.compile(
    r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(?:\.\d+)? "
    r"sysadminctl\[\d+(?::\d+)?\] "
)
SECONDS = re.compile(r"screenLock delay is (0|[1-9][0-9]{0,9}) seconds")


class InputError(ValueError):
    pass


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        raise InputError("invalid_arguments")


def unknown(reason, **fields):
    return dict(state="unknown", reason=reason, **fields)


# Layouts checked against macOS SDK bsm/audit.h and bsm/audit_session.h.
class AuditMask(ctypes.Structure):
    _fields_ = [("success", ctypes.c_uint), ("failure", ctypes.c_uint)]


class AuditTermID(ctypes.Structure):
    _fields_ = [("port", ctypes.c_int32), ("type", ctypes.c_uint32),
                ("addr", ctypes.c_uint32 * 4)]


class AuditInfo(ctypes.Structure):
    _fields_ = [("auid", ctypes.c_uint32), ("mask", AuditMask),
                ("term", AuditTermID), ("asid", ctypes.c_int32),
                ("flags", ctypes.c_uint64)]


def read_audit_session():
    try:
        library = ctypes.CDLL("/usr/lib/libbsm.dylib", use_errno=True)
        call = library.getaudit_addr
        call.argtypes = [ctypes.POINTER(AuditInfo), ctypes.c_int]
        call.restype = ctypes.c_int
        info = AuditInfo()
        rc = call(ctypes.byref(info), ctypes.sizeof(info))
    except (OSError, AttributeError):
        return unknown("api_unavailable")
    if rc != 0:
        return unknown("api_failed", rc=rc)
    return {"state": "known", "rc": rc, "auid": info.auid,
            "asid": info.asid, "flags": info.flags}


def read_security_session():
    try:
        library = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")
        call = library.SessionGetInfo
        call.argtypes = [ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32),
                         ctypes.POINTER(ctypes.c_uint32)]
        call.restype = ctypes.c_int32
        session_id, flags = ctypes.c_uint32(), ctypes.c_uint32()
        rc = call(ctypes.c_uint32(0xffffffff), ctypes.byref(session_id), ctypes.byref(flags))
    except (OSError, AttributeError):
        return unknown("api_unavailable")
    if rc != 0:
        return unknown("api_failed", rc=rc)
    return {"state": "known", "rc": rc, "id": session_id.value, "flags": flags.value}


def run_command(argv):
    """Only these two fixed read commands can reach subprocess.run."""
    if tuple(argv) not in ALLOWED_COMMANDS:
        raise InputError("command_not_allowed")
    try:
        return subprocess.run(list(argv), shell=False, capture_output=True,
                              timeout=15, check=False)
    except subprocess.TimeoutExpired:
        return unknown("timeout")
    except PermissionError:
        return unknown("permission_denied")
    except FileNotFoundError:
        return unknown("command_unavailable")
    except OSError:
        return unknown("command_failed")


def decoded_lines(stdout, stderr):
    """Decode privately; callers emit only validated values, never these buffers."""
    lines = []
    for stream in (stdout, stderr):
        if isinstance(stream, bytes):
            stream = stream.decode("utf-8")
        if not isinstance(stream, str) or len(stream) > 16384:
            raise ValueError("unexpected_output")
        for line in stream.splitlines():
            line = line.strip()
            if line:
                lines.append(line)
    return lines


def parse_screen_lock(stdout, stderr, exit_code):
    """Recognize one native status line, without treating it as target proof."""
    if exit_code != 0:
        return unknown("command_failed", exitCode=exit_code)
    try:
        lines = decoded_lines(stdout, stderr)
    except (UnicodeError, ValueError):
        return unknown("unexpected_output", exitCode=exit_code)
    if len(lines) != 1:
        return unknown("unexpected_output", exitCode=exit_code)
    line = PREFIX.sub("", lines[0], count=1)
    if line == "screenLock is off":
        reported = {"kind": "off"}
    elif line == "screenLock delay is immediate":
        reported = {"kind": "immediate", "delaySeconds": 0}
    else:
        match = SECONDS.fullmatch(line)
        if match is None:
            return unknown("unexpected_output", exitCode=exit_code)
        reported = {"kind": "delay", "delaySeconds": int(match.group(1))}
    return {"state": "known", "exitCode": exit_code, "line": line, "reported": reported}


def parse_manager_uid(stdout, stderr, exit_code):
    if exit_code != 0:
        return unknown("command_failed", exitCode=exit_code)
    try:
        lines = decoded_lines(stdout, stderr)
        # manageruid writes its number to stdout; stderr must be empty.
        stderr_empty = not stderr.strip()
    except (UnicodeError, ValueError):
        return unknown("unexpected_output", exitCode=exit_code)
    if len(lines) != 1 or not stderr_empty or not re.fullmatch(r"0|[1-9][0-9]{0,9}", lines[0]):
        return unknown("unexpected_output", exitCode=exit_code)
    return {"state": "known", "exitCode": exit_code, "uid": int(lines[0])}


def collect_command(argv, parser):
    result = run_command(argv)
    if isinstance(result, dict):
        return result
    return parser(result.stdout, result.stderr, result.returncode)


def inspect_session(expected_user=None):
    uid, euid = os.getuid(), os.geteuid()
    # Check both identities before loading libraries or launching commands.
    if uid == 0 or euid == 0:
        return unknown("run_as_non_root", targetVerified=False, actualLock="unknown"), 2
    if expected_user is not None:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]{0,63}", expected_user):
            raise InputError("invalid_expected_user")
        try:
            expected_uid = pwd.getpwnam(expected_user).pw_uid
        except (KeyError, OSError):
            return unknown("expected_user_unavailable", targetVerified=False, actualLock="unknown"), 2
        if uid != expected_uid or euid != expected_uid:
            return unknown("expected_user_mismatch", targetVerified=False, actualLock="unknown"), 2
    if platform.system() != "Darwin":
        return unknown("macos_required", targetVerified=False, actualLock="unknown"), 2
    result = {
        "identity": {"uid": uid, "euid": euid, "HOME": os.environ.get("HOME")},
        "audit": read_audit_session(),
        "securitySession": read_security_session(),
        "managerUID": collect_command(ALLOWED_COMMANDS[0], parse_manager_uid),
        "screenLock": collect_command(ALLOWED_COMMANDS[1], parse_screen_lock),
        # UID, audit identity and launchd manager are separate evidence. Even a
        # coherent tuple cannot establish how sysadminctl resolved a GUI domain.
        # Missing/nil preferences can also produce exit 0 + 'immediate'.
        "targetVerified": False,
        "actualLock": "unknown",
    }
    return result, 0


def main(argv=None):
    parser = JsonArgumentParser(description=__doc__, add_help=False)
    parser.add_argument("--help", action="store_true")
    parser.add_argument("--expected-user")
    try:
        args = parser.parse_args(argv)
        if args.help:
            result, code = {"description": __doc__, "usage":
                            "inspect_session.py [--expected-user SHORT_NAME] [--help]"}, 0
        else:
            result, code = inspect_session(args.expected_user)
    except InputError as error:
        result, code = unknown(str(error), targetVerified=False, actualLock="unknown"), 2
    print(json.dumps(result, ensure_ascii=True, sort_keys=True))
    return code


if __name__ == "__main__":
    sys.exit(main())
