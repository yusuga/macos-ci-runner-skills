#!/usr/bin/env python3
"""Bounded macOS peer-authenticated recovery client (Python 3.9+ stdlib)."""

import argparse
import ctypes
import json
import math
import os
import socket
import sys
import time

REQUEST_LIMIT = 1024
RESPONSE_LIMIT = 256 * 1024
CONNECT_TIMEOUT = 3.0
SEND_TIMEOUT = 3.0
# The server may run three bounded 10-second native observations for status.
RESPONSE_TIMEOUT = 35.0
OPERATIONS = ("status", "logs", "restart")


class ClientError(Exception):
    def __init__(self, code, outcome_unknown=False):
        super().__init__(code)
        self.code = code
        self.outcome_unknown = outcome_unknown


def peer_uid(connection):
    """Read the connected peer's effective UID; never infer it from path owner."""
    if sys.platform != "darwin":
        raise ClientError("macos_required")
    try:
        library = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
        getpeereid = library.getpeereid
        getpeereid.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_uint),
                              ctypes.POINTER(ctypes.c_uint)]
        getpeereid.restype = ctypes.c_int
        uid, gid = ctypes.c_uint(), ctypes.c_uint()
        if getpeereid(connection.fileno(), ctypes.byref(uid), ctypes.byref(gid)):
            raise ClientError("peer_credentials_unavailable")
        return uid.value
    except (OSError, AttributeError):
        raise ClientError("peer_credentials_unavailable") from None


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _reject_constant(value):
    raise ValueError("nonfinite number")


def _finite_float(value):
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("nonfinite number")
    return result


def decode_response(raw):
    if not raw or len(raw) > RESPONSE_LIMIT:
        raise ClientError("invalid_response_size")
    try:
        result = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                            parse_constant=_reject_constant, parse_float=_finite_float)
    except (UnicodeError, ValueError, RecursionError):
        raise ClientError("invalid_response_json") from None
    if not isinstance(result, dict) or type(result.get("ok")) is not bool:
        raise ClientError("invalid_response_schema")
    return result


def request(socket_path, server_uid, operation):
    """Issue exactly one request. No retry, shell, subprocess, or fallback."""
    if os.geteuid() == 0:
        raise ClientError("root_client_refused")
    if (type(server_uid) is not int or not 0 < server_uid <= 0xFFFFFFFF or
            operation not in OPERATIONS or not isinstance(socket_path, str) or
            not os.path.isabs(socket_path) or "\x00" in socket_path):
        raise ClientError("invalid_arguments")
    payload = json.dumps({"op": operation}, separators=(",", ":")).encode("utf-8")
    if len(payload) > REQUEST_LIMIT:
        raise ClientError("invalid_request_size")
    sent = False
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(CONNECT_TIMEOUT)
            connection.connect(socket_path)
            if peer_uid(connection) != server_uid:
                raise ClientError("server_uid_mismatch")
            connection.settimeout(SEND_TIMEOUT)
            # Even a failed sendall may have delivered a complete request.
            sent = True
            connection.sendall(payload)
            connection.shutdown(socket.SHUT_WR)
            deadline = time.monotonic() + RESPONSE_TIMEOUT
            raw = bytearray()
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ClientError("response_timeout")
                connection.settimeout(remaining)
                chunk = connection.recv(min(65536, RESPONSE_LIMIT + 1 - len(raw)))
                if not chunk:
                    break
                raw.extend(chunk)
                if len(raw) > RESPONSE_LIMIT:
                    raise ClientError("invalid_response_size")
            return decode_response(raw)
    except ClientError as exc:
        if sent and operation == "restart":
            exc.outcome_unknown = True
        raise
    except (OSError, ValueError):
        raise ClientError("transport_error", sent and operation == "restart") from None


def positive_uid(value):
    try:
        uid = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("positive UID required") from None
    if not 0 < uid <= 0xFFFFFFFF:
        raise argparse.ArgumentTypeError("positive UID required")
    return uid


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket", required=True, help="installed control socket (absolute path)")
    parser.add_argument("--server-uid", required=True, type=positive_uid, help="expected CI UID")
    parser.add_argument("--op", required=True, choices=OPERATIONS)
    args = parser.parse_args(argv)
    try:
        response = request(args.socket, args.server_uid, args.op)
    except ClientError as exc:
        print(json.dumps({"ok": False, "error": exc.code,
                          "outcome_unknown": exc.outcome_unknown}, separators=(",", ":")))
        return 2
    print(json.dumps(response, ensure_ascii=True, allow_nan=False, separators=(",", ":")))
    return 0 if response["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
