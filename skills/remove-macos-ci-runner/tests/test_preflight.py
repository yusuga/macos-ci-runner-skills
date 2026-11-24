"""Deterministic fixtures; never create users, alter ACLs, or invoke runner code."""
import contextlib
import copy
import importlib.util
import io
import json
import os
from pathlib import Path
import plistlib
import tempfile
import unittest
from unittest import mock

SPEC = importlib.util.spec_from_file_location('preflight', Path(__file__).resolve().parents[1] / 'scripts' / 'preflight.py')
p = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(p)
USER = '12345678-1234-1234-1234-1234567890AB'
GROUP = 'AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE'


class FakeResolver:
    def resolve(self, value):
        if value in ('user:ci', 'user:' + USER, USER):
            return 'user:' + USER
        if value in ('group:everyone', 'group:' + GROUP, GROUP):
            return 'group:' + GROUP
        raise p.CheckError('unknown_principal')


class Fixtures(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        # /var may itself be a symlink on macOS: fixtures use the native real path.
        self.base = Path(self.temp.name).resolve()
        self.home = self.base / 'home'; self.home.mkdir()
        self.runners = self.home / 'runners'; self.runners.mkdir()
        self.root = self.runners / 'target'; self.root.mkdir()
        self.agents = self.home / 'Library' / 'LaunchAgents'; self.agents.mkdir(parents=True)
        self.plist = self.agents / 'target.plist'
        self.program = self.root / 'runsvc.sh'; self.program.write_text('# fixture only\n')
        self.registry = self.root / '.runner'
        self.registry.write_text('\ufeff' + json.dumps(dict(agentId=42, agentName='fixture', gitHubUrl='https://github.example/owner/repo', secret='DO_NOT_DISCLOSE')))
        self.manifest = dict(account=dict(name='fixture', uid=os.getuid(), uuid=USER, home=str(self.home)),
                             runner=dict(root=str(self.root), id=42, name='fixture', repository='https://github.example/owner/repo'),
                             service=dict(plist=str(self.plist), label='fixture.service', program=str(self.program), working_directory=str(self.root)))
        self.plist.write_bytes(plistlib.dumps(dict(Label='fixture.service', ProgramArguments=[str(self.program)], WorkingDirectory=str(self.root), EnvironmentVariables={'SECRET': 'DO_NOT_DISCLOSE'})))
        self.account_patch = mock.patch.object(p, 'account_identity', return_value=self.manifest['account'].copy())
        self.account_patch.start()
        self.addCleanup(self.account_patch.stop)
        self.addCleanup(self.temp.cleanup)

    def assert_check_error(self, fn, code=None, status=None):
        with self.assertRaises(p.CheckError) as raised:
            fn()
        if code:
            self.assertEqual(raised.exception.code, code)
        if status:
            self.assertEqual(raised.exception.status, status)

    def snapshot(self, raw=None):
        raw = raw or ['user:ci deny read,write,file_inherit', 'group:everyone allow read']
        return dict(path=str(self.home), **p.fingerprint(self.home.stat()), raw=raw,
                    canonical=[p.parse_ace(x, FakeResolver()) for x in raw])

    def test_auxiliary_files_do_not_require_full_item_match(self):
        (self.root / 'extra.txt').write_text('preserve')
        (self.home / 'ordinary.txt').write_text('preserve')
        result, code = p.runner_check(self.manifest)
        self.assertEqual(code, 0)
        self.assertNotIn('DO_NOT_DISCLOSE', json.dumps(result))

    def test_registry_identity_variants(self):
        for field, value in [('agentId', 43), ('agentId', True), ('agentName', 'other'), ('gitHubUrl', 'https://github.example/owner/other')]:
            data = dict(agentId=42, agentName='fixture', gitHubUrl='https://github.example/owner/repo')
            data[field] = value; self.registry.write_text(json.dumps(data))
            self.assert_check_error(lambda: p.runner_check(self.manifest))

    def test_uid_uuid_home_mismatch(self):
        for field, value in [('uid', os.getuid() + 1), ('uuid', GROUP), ('home', str(self.base))]:
            manifest = copy.deepcopy(self.manifest); manifest['account'][field] = value
            self.assert_check_error(lambda: p.runner_check(manifest), 'account_identity_mismatch', 1)

    def test_plist_label_program_and_working_directory(self):
        for field, value in [('Label', 'other'), ('Program', '/wrong'), ('WorkingDirectory', str(self.home))]:
            data = plistlib.loads(self.plist.read_bytes()); data[field] = value
            with mock.patch.object(plistlib, 'loads', return_value=data):
                self.assert_check_error(lambda: p.runner_check(self.manifest), 'service_identity_mismatch')

    def test_runner_and_agents_scope(self):
        other = self.runners / 'other'; other.mkdir(); (other / '.runner').write_text('do not read')
        extra = self.agents / 'other.plist'; extra.write_text('do not read')
        result, status = p.runner_check(self.manifest)
        self.assertEqual(status, 0); self.assertEqual(result['other_runners'], [str(other)])
        manifest = copy.deepcopy(self.manifest); manifest['scope'] = 'account'
        self.assertEqual(p.runner_check(manifest)[1], 1)
        (other / '.runner').unlink(); manifest['approved_agents'] = [str(extra)]
        self.assertEqual(p.runner_check(manifest)[1], 0)

    def test_inaccessible_sibling_is_uninspected_without_failing_target(self):
        sibling = self.runners / 'private'; sibling.mkdir()
        original_listdir = os.listdir
        def restricted(fd):
            if os.fstat(fd).st_ino == sibling.stat().st_ino:
                raise PermissionError('DO_NOT_DISCLOSE')
            return original_listdir(fd)
        with mock.patch.object(p.os, 'listdir', side_effect=restricted):
            result, status = p.runner_check(self.manifest)
            self.assertEqual(status, 0)
            self.assertEqual(result['uninspected'], [dict(path=str(sibling), code='survey_acquisition_unknown')])
            self.assertNotIn('DO_NOT_DISCLOSE', json.dumps(result))
            manifest = copy.deepcopy(self.manifest); manifest['scope'] = 'account'
            self.assertEqual(p.runner_check(manifest)[1], 1)

    def test_snapshot_rejects_replaced_restored_path(self):
        def swap(args):
            moved = self.base / 'moved'
            self.home.rename(moved); moved.rename(self.home)
            return b'drwx------+ fixture\n'
        with mock.patch.object(p, 'native', side_effect=swap):
            self.assert_check_error(lambda: p.acl_snapshot(str(self.home), FakeResolver()), 'path_metadata_changed', 1)

    def test_missing_paths_are_explicit_partial_resume(self):
        self.registry.unlink(); self.program.unlink(); self.root.rmdir(); self.plist.unlink()
        result, status = p.runner_check(self.manifest)
        self.assertEqual(status, 1); self.assertEqual(result['check'], 'partial_resume_required')
        self.assertEqual(result['paths']['root']['state'], 'not_applicable_missing')
        self.assertEqual(result['paths']['plist']['state'], 'not_applicable_missing')

    def test_missing_home_and_parents_support_resume(self):
        import shutil
        shutil.rmtree(self.home)
        result, status = p.runner_check(self.manifest)
        self.assertEqual(status, 1)
        self.assertEqual(result['paths']['home']['state'], 'not_applicable_missing')
        self.assertEqual(len(result['uninspected']), 2)

    def test_symlink_leaf_and_ancestor_rejected(self):
        link = self.base / 'link'; link.symlink_to(self.home, target_is_directory=True)
        for path in (str(link), str(link / 'runners')):
            self.assert_check_error(lambda: p.CheckedPath(path, 'directory').__enter__(), 'symlink_or_nondirectory', 1)
        self.registry.unlink(); self.registry.symlink_to(self.program)
        self.assert_check_error(lambda: p.runner_check(self.manifest), 'symlink_or_nondirectory', 1)

    def test_non_regular_and_size_limit(self):
        self.registry.unlink(); self.registry.mkdir()
        self.assert_check_error(lambda: p.load(str(self.registry)), 'wrong_file_type')
        self.registry.rmdir(); self.registry.write_bytes(b'x' * (p.MAX_BYTES + 1))
        self.assert_check_error(lambda: p.load(str(self.registry)), 'file_too_large')

    def test_swap_after_open_is_detected(self):
        with p.CheckedPath(str(self.registry), 'file') as checked:
            self.registry.rename(self.root / 'old')
            self.registry.symlink_to(self.program)
            self.assert_check_error(checked.read, 'path_identity_changed', 1)

    def test_parent_identity_and_nonempty_retention(self):
        st = self.root.stat()
        result, status = p.parent_check(str(self.root), st.st_uid, st.st_dev, st.st_ino)
        self.assertEqual(status, 1); self.assertEqual(result['action'], 'retain')
        self.assert_check_error(lambda: p.parent_check(str(self.root), st.st_uid, st.st_dev, st.st_ino + 1), 'parent_identity_mismatch')
        empty = self.base / 'empty'; empty.mkdir(); st = empty.stat()
        self.assertEqual(p.parent_check(str(empty), st.st_uid, st.st_dev, st.st_ino)[1], 0)
        self.assertTrue(empty.is_dir())

    def test_snapshot_raw_canonical_and_absolute_native(self):
        output = b'drwx------+ fixture\n 0: user:ci deny read,write\n 1: group:everyone inherited allow read,file_inherit\n'
        with mock.patch.object(p, 'native', return_value=output) as call:
            result = p.acl_snapshot(str(self.home), FakeResolver())
        self.assertEqual(len(result['raw']), 2); self.assertEqual(len(result['canonical']), 2)
        self.assertEqual(call.call_args[0][0][-1], str(self.home))
        self.assertEqual(call.call_args[0][0][0], '/bin/ls')
        self.assertTrue(result['canonical'][1]['inherited'])

    def test_acl_semantic_principal_and_permission_order_equivalence(self):
        baseline = self.snapshot()
        current = self.snapshot(['user:' + USER + ' deny file_inherit,write,read', 'group:' + GROUP + ' allow read'])
        result = p.acl_plan(baseline, current, 'user:' + USER, FakeResolver())
        self.assertEqual(result['index'], 0)
        self.assertEqual(result['expected_after'], current['canonical'][1:])
        self.assertEqual(result['authorization'], 'requires_separate_construction_record')

    def test_acl_change_order_duplicates_rights_flags_effect_identity(self):
        baseline = self.snapshot()
        variants = [self.snapshot(list(reversed(baseline['raw']))),
                    self.snapshot(baseline['raw'] + [baseline['raw'][1]]),
                    self.snapshot(['user:ci deny read,file_inherit', baseline['raw'][1]]),
                    self.snapshot(['user:ci deny read,write', baseline['raw'][1]]),
                    self.snapshot(['user:ci allow read,write,file_inherit', baseline['raw'][1]])]
        altered = copy.deepcopy(baseline); altered['inode'] += 1; variants.append(altered)
        for current in variants:
            self.assert_check_error(lambda: p.acl_plan(baseline, current, 'user:' + USER, FakeResolver()), status=1)

    def test_duplicate_target_rejected(self):
        baseline = self.snapshot(['user:ci deny read', 'user:ci allow write'])
        self.assert_check_error(lambda: p.acl_plan(baseline, baseline, 'user:' + USER, FakeResolver()), 'subject_not_unique', 1)

    def test_canonical_forgery_rejected(self):
        baseline = self.snapshot(); baseline['canonical'][0]['effect'] = 'allow'
        self.assert_check_error(lambda: p.acl_plan(baseline, baseline, 'user:' + USER, FakeResolver()), 'snapshot_canonical_mismatch', 1)

    def test_unknown_acl_grammar_and_principal(self):
        for raw in ('user:ci deny frobnicate', 'user:ci frob read', 'user:ci deny read,read', 'unknown deny read', 'user:ci deny file_inherit'):
            self.assert_check_error(lambda: p.parse_ace(raw, FakeResolver()))
        for output in (b'', b'header\n unexpected', b'header\n 1: user:ci deny read'):
            self.assert_check_error(lambda: p.parse_acl(output, FakeResolver()))

    def test_manifest_validation(self):
        for section, key, value in [('runner', 'root', 'relative'), ('account', 'uid', True), ('account', 'uuid', 'wrong'), ('runner', 'repository', 'https://user:secret@host/a/b')]:
            manifest = copy.deepcopy(self.manifest); manifest[section][key] = value
            self.assert_check_error(lambda: p.runner_check(manifest))

    def test_cli_json_no_secret_on_invalid_input(self):
        output, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(stderr):
            status = p.main(['parent', '--path', 'DO_NOT_DISCLOSE', '--uid', 'not-an-int-SECRET', '--device', '0', '--inode', '0'])
        self.assertEqual(status, 2); self.assertEqual(stderr.getvalue(), '')
        self.assertNotIn('SECRET', output.getvalue())
        self.assertEqual(json.loads(output.getvalue())['stage'], 'input')

    def test_cli_unknown_argument_json_no_input_echo(self):
        output, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(stderr):
            status = p.main(['acl-snapshot', '--path', str(self.home), '--DO_NOT_DISCLOSE'])
        self.assertEqual(status, 2)
        self.assertEqual(stderr.getvalue(), '')
        self.assertNotIn('DO_NOT_DISCLOSE', output.getvalue())
        self.assertEqual(json.loads(output.getvalue())['code'], 'invalid_arguments')

    def test_cli_fixture_preserves_content(self):
        path = self.base / 'manifest.json'; path.write_text(json.dumps(self.manifest))
        before = {str(x): x.read_bytes() for x in self.base.rglob('*') if x.is_file()}
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = p.main(['runner', '--manifest', str(path)])
        self.assertEqual(status, 0); self.assertEqual(json.loads(output.getvalue())['stage'], 'runner')
        self.assertNotIn('DO_NOT_DISCLOSE', output.getvalue())
        self.assertEqual(before, {str(x): x.read_bytes() for x in self.base.rglob('*') if x.is_file()})


class NativeContracts(unittest.TestCase):
    def test_resolver_name_uuid_everyone_and_roundtrip(self):
        responses = {
            ('getuuid', '-U', 'ci'): USER, ('getid', '-X', USER): 'uid: 501', ('getuuid', '-u', '501'): USER,
            ('getuuid', '-G', 'everyone'): GROUP, ('getid', '-X', GROUP): 'gid: 12', ('getuuid', '-g', '12'): GROUP,
        }
        resolver = p.Resolver()
        with mock.patch.object(resolver, 'command', side_effect=lambda *args: responses[args]):
            self.assertEqual(resolver.resolve('user:ci'), 'user:' + USER)
            self.assertEqual(resolver.resolve(USER), 'user:' + USER)
            self.assertEqual(resolver.resolve('group:everyone'), 'group:' + GROUP)
            self.assertEqual(resolver.resolve('group:' + GROUP), 'group:' + GROUP)
            with self.assertRaises(p.CheckError):
                resolver.resolve('user:' + GROUP)

    def test_resolver_unknown_kind_and_roundtrip_fail_closed(self):
        resolver = p.Resolver()
        for responses in (['uid: unknown'], ['uid: 501', GROUP]):
            with mock.patch.object(resolver, 'command', side_effect=responses):
                with self.assertRaises(p.CheckError):
                    resolver.resolve(USER)

    def test_native_no_shell_timeout_and_secret_stderr_suppressed(self):
        response = mock.Mock(returncode=5, stdout=b'DO_NOT_DISCLOSE')
        with mock.patch.object(p.subprocess, 'run', return_value=response) as run:
            with self.assertRaises(p.CheckError) as raised:
                p.native(['/usr/bin/dsmemberutil', 'getid'])
        self.assertEqual(raised.exception.native_exit, 5)
        self.assertEqual(run.call_args.kwargs['stderr'], p.subprocess.DEVNULL)
        self.assertEqual(run.call_args.kwargs['timeout'], 10)
        self.assertNotIn('shell', run.call_args.kwargs)

    def test_account_pwd_directory_services_agreement(self):
        values = {'dsAttrTypeStandard:GeneratedUID': [USER], 'dsAttrTypeStandard:UniqueID': ['501'], 'dsAttrTypeStandard:NFSHomeDirectory': ['/Users/fixture']}
        with mock.patch.object(p.pwd, 'getpwnam', return_value=mock.Mock(pw_uid=501, pw_dir='/Users/fixture')), mock.patch.object(p, 'native', return_value=plistlib.dumps(values)):
            self.assertEqual(p.account_identity('fixture')['uuid'], USER)
            values['dsAttrTypeStandard:UniqueID'] = ['502']
            with mock.patch.object(p, 'native', return_value=plistlib.dumps(values)):
                with self.assertRaises(p.CheckError):
                    p.account_identity('fixture')


if __name__ == '__main__':
    unittest.main()
