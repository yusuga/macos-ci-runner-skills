#!/usr/bin/env python3
"""Render fixed recovery-helper artifacts; never install or execute them."""
import argparse
import hashlib
import json
import os
import plistlib
import re
import sys

ROOT = '/Library/Application Support/CodexRunnerRecovery'
LABEL = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,179}\Z')
USER = re.compile(r'[a-z_][a-z0-9_-]{0,31}\Z')


def absolute_path(value):
    if not isinstance(value, str) or not value.startswith('/') or value.startswith('//') or any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in value) or os.path.normpath(value) != value or value == '/':
        raise ValueError('invalid_path')
    return value


def make_config(ci_user, ci_home, ci_uid, caller_uids, runner_root, runner_label, python):
    if not USER.fullmatch(ci_user) or type(ci_uid) is not int or ci_uid <= 0:
        raise ValueError('invalid_identity')
    absolute_path(ci_home)
    absolute_path(runner_root)
    absolute_path(python)
    if os.path.commonpath([ci_home, runner_root]) != ci_home or runner_root == ci_home:
        raise ValueError('runner_outside_home')
    if not LABEL.fullmatch(runner_label):
        raise ValueError('invalid_label')
    if not caller_uids or any(type(uid) is not int or uid <= 0 or uid == ci_uid for uid in caller_uids):
        raise ValueError('invalid_callers')
    if len(set(caller_uids)) != len(caller_uids):
        raise ValueError('duplicate_callers')
    digest = hashlib.sha256(('{}\0{}\0{}'.format(ci_uid, runner_label, runner_root)).encode()).hexdigest()[:16]
    base = ROOT + '/' + digest
    helper = 'com.codex.runner-recovery.' + digest
    if helper == runner_label:
        raise ValueError('label_collision')
    return dict(version=1, ci_user=ci_user, ci_home=ci_home, ci_uid=ci_uid,
                caller_uids=sorted(caller_uids), runner_root=runner_root,
                runner_label=runner_label, helper_label=helper, base=base,
                runtime=base + '/runtime', socket=base + '/runtime/recovery.sock', python=python)


def manifest(config):
    return dict(base=config['base'], runtime=config['runtime'], socket=config['socket'],
                config=config['base'] + '/config.json', script=config['base'] + '/recovery_service.py',
                helper_label=config['helper_label'],
                plistPath=config['ci_home'] + '/Library/LaunchAgents/' + config['helper_label'] + '.plist')


def launchagent(config):
    paths = manifest(config)
    return dict(Label=config['helper_label'], RunAtLoad=True, KeepAlive=True,
                ThrottleInterval=30, LimitLoadToSessionType='Aqua', ProcessType='Background',
                ProgramArguments=[config['python'], '-I', '-B', paths['script'], '--config', paths['config']],
                WorkingDirectory=config['base'], StandardOutPath='/dev/null', StandardErrorPath='/dev/null',
                EnvironmentVariables=dict(HOME=config['ci_home'], USER=config['ci_user'],
                                          LOGNAME=config['ci_user'], PATH='/usr/bin:/bin:/usr/sbin:/sbin'))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('ci-user', 'ci-home', 'runner-root', 'runner-label', 'python'):
        parser.add_argument('--' + option, required=True)
    parser.add_argument('--ci-uid', type=int, required=True)
    parser.add_argument('--caller-uid', type=int, action='append', required=True)
    parser.add_argument('--format', choices=('config', 'plist', 'manifest'), required=True)
    args = parser.parse_args(argv)
    try:
        config = make_config(args.ci_user, args.ci_home, args.ci_uid, args.caller_uid,
                             args.runner_root, args.runner_label, args.python)
    except (ValueError, TypeError):
        parser.error('invalid recovery-helper inputs')
    if args.format == 'plist':
        sys.stdout.buffer.write(plistlib.dumps(launchagent(config), sort_keys=False))
    else:
        print(json.dumps(config if args.format == 'config' else manifest(config), indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
