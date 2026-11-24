#!/usr/bin/env python3
"""Read-only setup acceptance probe; never requests a restart or authentication."""
import argparse
import ctypes
import json
import os
import socket
import sys
import time


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate_key')
        result[key] = value
    return result


def peer_uid(connection):
    library = ctypes.CDLL('/usr/lib/libSystem.B.dylib', use_errno=True)
    function = library.getpeereid
    function.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint)]
    function.restype = ctypes.c_int
    uid, gid = ctypes.c_uint(), ctypes.c_uint()
    if function(connection.fileno(), ctypes.byref(uid), ctypes.byref(gid)):
        raise ValueError('peer_unavailable')
    return uid.value


def observe(path, expected_uid, operation):
    if operation not in ('status', 'logs') or type(expected_uid) is not int or expected_uid <= 0:
        raise ValueError('invalid_input')
    if not isinstance(path, str) or not path.startswith('/') or len(os.fsencode(path)) > 103:
        raise ValueError('invalid_socket')
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(3)
        connection.connect(path)
        if peer_uid(connection) != expected_uid:
            raise ValueError('wrong_server')
        connection.sendall(json.dumps({'op': operation}).encode('ascii'))
        connection.shutdown(socket.SHUT_WR)
        deadline = time.monotonic() + 35
        data = bytearray()
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ValueError('response_timeout')
            connection.settimeout(remaining)
            chunk = connection.recv(min(8192, 262145 - len(data)))
            if not chunk:
                break
            data.extend(chunk)
            if len(data) > 262144:
                raise ValueError('response_limit')
    value = json.loads(bytes(data).decode('utf-8'), object_pairs_hook=unique,
                       parse_constant=lambda unused: (_ for _ in ()).throw(ValueError('nonfinite')))
    if not isinstance(value, dict) or type(value.get('ok')) is not bool:
        raise ValueError('invalid_response')
    return value


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--socket', required=True)
    parser.add_argument('--server-uid', required=True, type=int)
    args = parser.parse_args(argv)
    if os.geteuid() == 0:
        print(json.dumps({'ok': False, 'error': 'root_forbidden'}))
        return 2
    try:
        status = observe(args.socket, args.server_uid, 'status')
        logs = observe(args.socket, args.server_uid, 'logs')
        # Never echo server-controlled strings, exception text, or native output.
        result = {'ok': status['ok'] and logs['ok'], 'server_uid': args.server_uid,
                  'status_ok': status['ok'], 'logs_ok': logs['ok'],
                  'manager_uid_matches': status.get('manageruid') == args.server_uid,
                  'processes_truncated': status.get('processes_truncated') is not False,
                  'logs_truncated': logs.get('truncated') is not False,
                  'logs_scan_truncated': logs.get('scan_truncated') is not False}
        result['ok'] = result['ok'] and result['manager_uid_matches']
        print(json.dumps(result, sort_keys=True))
        return 0 if result['ok'] else 1
    except (OSError, ValueError, RecursionError):
        print(json.dumps({'ok': False, 'error': 'observation_failed'}))
        return 2


if __name__ == '__main__':
    sys.exit(main())
