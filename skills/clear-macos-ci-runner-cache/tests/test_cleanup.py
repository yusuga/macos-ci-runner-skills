"""Real filesystem fixtures; OS/account/process/simulator observations are mocked.

All files live below this worktree's .work-tmp staging directory. These tests
never operate an actual runner, cache, service, or Simulator.
"""
import contextlib
import copy
import datetime as dt
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

SKILL_ROOT = Path(__file__).resolve().parents[1]
FIXTURE_ROOT = Path(os.environ.get('MAINTENANCE_TEST_ROOT', str(Path.cwd() / '.work-tmp/clear-runner-cache-tests')))
SPEC = importlib.util.spec_from_file_location('cleanup_under_test', SKILL_ROOT / 'scripts/cleanup_caches.py')
cleanup = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(cleanup)
REAL_VERIFY_ACCOUNT = cleanup.verify_account
REAL_RMTREE = shutil.rmtree
REAL_UNLINK = os.unlink


class CleanupTests(unittest.TestCase):
    def setUp(self):
        FIXTURE_ROOT.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix='cleanup-fixture-', dir=FIXTURE_ROOT)
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name) / 'cihome'
        self.runner = self.home / 'actions-runners/repository'
        self.runner.mkdir(parents=True)
        self.uid = os.geteuid()
        if self.uid == 0:
            self.skipTest('Real filesystem fixtures require a non-root CI owner')
        self.request = {
            'ci_user': 'fixture_ci', 'ci_uid': self.uid,
            'ci_generated_uid': '01234567-89ab-cdef-0123-456789abcdef',
            'home': str(self.home), 'runner_root': str(self.runner),
            'runner_id': 42, 'service_label': 'actions.runner.fixture.repository',
            'protected_paths': [],
        }
        self.warm = Path('.local/state/fixture-project/ci-warm-smoke-v1')
        self.build = self.write('Library/Developer/Xcode/DerivedData/App/Build/object.o', b'compiled-output').parent
        self.sentinel_paths = [
            self.write('actions-runners/repository/.runner', b'runner-registration'),
            self.write('actions-runners/repository/.credentials', b'secret-fixture'),
            self.write('Library/LaunchAgents/actions.runner.fixture.repository.plist', b'launch-agent'),
            self.write('workspace/.git/config', b'git-config'),
            self.write('workspace/Source.swift', b'source-code'),
            self.write('evidence/run.xcresult/result', b'original-result').parent,
        ]
        self.request['protected_paths'] = [str(p) for p in self.sentinel_paths]
        self.account = self.patch_context(mock.patch.object(cleanup, 'verify_account'))
        self.processes = self.patch_context(mock.patch.object(cleanup, 'processes', return_value=[]))
        # A forgotten mock cannot issue a command against the real machine.
        self.commands = self.patch_context(mock.patch.object(cleanup.subprocess, 'run', side_effect=AssertionError('real command forbidden')))

    def patch_context(self, context):
        value = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        return value

    def write(self, relative, data=b'fixture'):
        path = self.home / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def plan(self):
        return cleanup.make_plan(self.request)

    def receipt(self, plan):
        now = dt.datetime.now(dt.timezone.utc).isoformat()
        return {
            'target': copy.deepcopy(plan['target']),
            'maintenance_window_confirmed': True,
            'remote': {'complete': True, 'active_runs': 0, 'queued_runs': 0, 'checked_at': now},
            'local': dict.fromkeys(['listener_stopped', 'worker_absent', 'shared_users_absent',
                                    'other_runners_absent', 'observation_complete'], True) | {'checked_at': now},
            'runner_state': {'before': 'online', 'stopped_by_this_invocation': True, 'restore': 'pending'},
        }

    def run_clean(self, plan=None, receipt=None, output=None):
        plan = plan if plan is not None else self.plan()
        receipt = receipt if receipt is not None else self.receipt(plan)
        events = []
        def emit(row):
            # Exercise JSONL serialization as well as the semantic report.
            events.append(json.loads(json.dumps(row, allow_nan=False)))
            if output:
                output(row)
        code = cleanup.execute(plan, receipt, output=emit)
        self.assertEqual(events[0]['event'], 'begin')
        self.assertEqual(events[-1]['event'], 'finish')
        self.assertEqual(events[-1]['runner_state'], receipt['runner_state'])
        return code, events

    def assert_retained(self, plan, path, reason):
        rows = [row for row in plan['retained'] if row['path'] == str(path) and row['reason'] == reason]
        self.assertEqual(len(rows), 1)
        return rows[0]

    def assert_blocked(self, plan, receipt, error):
        code, events = self.run_clean(plan, receipt)
        self.assertEqual(code, 1)
        self.assertEqual(events[-1]['status'], 'blocked')
        self.assertEqual(events[-1]['error'], error)
        self.assertFalse(any(e['event'] == 'entry_started' for e in events))
        self.assertTrue(self.build.exists())
        return events

    def test_preview_then_clean_and_protected_hashes(self):
        plan = self.plan()
        self.assertEqual([c['path'] for c in plan['candidates']], [str(self.build)])
        self.assertGreater(plan['candidates'][0]['before']['logical_bytes'], 0)
        before = copy.deepcopy(plan['protected'])
        code, events = self.run_clean(plan)
        self.assertEqual(code, 0)
        self.assertFalse(self.build.exists())
        entries = [e for e in events if e['event'] == 'entry']
        self.assertEqual(entries[0]['status'], 'deleted')
        self.assertEqual(entries[0]['after'], cleanup.ZERO)
        self.assertTrue(events[-1]['protected_check']['unchanged'])
        self.assertEqual([cleanup.record(Path(r['path']), self.uid) for r in before], before)
        self.commands.assert_not_called()

    def test_cli_preview_is_jsonl_and_never_deletes(self):
        request_file = Path(self.temp.name) / 'request.json'
        request_file.write_text(json.dumps(self.request))
        stdout = io.StringIO()
        with mock.patch.object(sys, 'argv', ['cleanup_caches.py', 'preview', '--request', str(request_file)]), contextlib.redirect_stdout(stdout):
            result = cleanup.main()
        rows = [json.loads(line) for line in stdout.getvalue().splitlines()]
        self.assertEqual(result, 0)
        self.assertEqual([r['event'] for r in rows], ['begin', 'entry', 'finish'])
        self.assertEqual(rows[1]['status'], 'would_delete')
        self.assertEqual(rows[1]['before'], rows[1]['after'])
        self.assertTrue(self.build.exists())
        self.assertTrue(rows[-1]['protected_check']['unchanged'])
        self.commands.assert_not_called()

    def test_evidence_mixed_into_cache_preserves_whole_cache(self):
        evidence = self.write('Library/Developer/Xcode/DerivedData/App/Build/Logs/step.log', b'evidence')
        sibling = self.write('Library/Developer/Xcode/DerivedData/App/ModuleCache.noindex/module', b'cache').parent
        plan = self.plan()
        self.assertEqual([c['path'] for c in plan['candidates']], [str(sibling)])
        retained = self.assert_retained(plan, self.build, 'contains_evidence')
        self.assertEqual(retained['category'], 'build-cache')
        self.assertEqual(retained['before']['logical_bytes'], len(b'compiled-output') + len(b'evidence'))
        self.assertEqual(retained['before']['files'], 2)
        code, events = self.run_clean(plan)
        self.assertEqual(code, 1)
        self.assertEqual(events[-1]['status'], 'partial')
        self.assertEqual(evidence.read_bytes(), b'evidence')
        measured_after = {row['path']: row['after'] for row in events[-1]['retained_after']}
        self.assertEqual(measured_after[str(self.build)], retained['before'])
        self.assertTrue(self.build.exists())
        self.assertFalse(sibling.exists())

    def test_retained_size_is_unknown_after_ancestor_is_replaced_by_symlink(self):
        payload = self.write('Library/Developer/Xcode/DerivedData/Build/cache.bin', b'x' * 1024)
        self.assertEqual(cleanup.retained_size(str(payload.parent), self.home, self.uid)['logical_bytes'], 1024)
        ancestor = self.home / 'Library/Developer/Xcode/DerivedData'
        saved = ancestor.with_name('DerivedData-planned-original')
        ancestor.rename(saved)
        empty = Path(self.temp.name) / 'unrelated-empty-directory'
        empty.mkdir()
        ancestor.symlink_to(empty, target_is_directory=True)
        measured = cleanup.retained_size(str(payload.parent), self.home, self.uid)
        self.assertIsNone(measured)
        self.assertNotEqual(measured, cleanup.ZERO)
        self.assertEqual((saved / 'Build/cache.bin').read_bytes(), b'x' * 1024)
        self.assertEqual(list(empty.iterdir()), [])
        self.commands.assert_not_called()

    def test_retained_size_known_missing_child_of_existing_parent_is_zero(self):
        missing = self.build / 'already-cleared-cache'
        before = cleanup.tree(self.home, self.uid, protect=False)[1]
        self.assertFalse(missing.exists())
        self.assertEqual(cleanup.retained_size(str(missing), self.home, self.uid), cleanup.ZERO)
        self.assertEqual(cleanup.tree(self.home, self.uid, protect=False)[1], before)
        self.commands.assert_not_called()

    def test_retained_size_missing_parent_is_unknown(self):
        missing = self.home / 'Library/nonexistent-parent/cache'
        self.assertFalse(missing.parent.exists())
        measured = cleanup.retained_size(str(missing), self.home, self.uid)
        self.assertIsNone(measured)
        self.assertNotEqual(measured, cleanup.ZERO)
        self.assertFalse(missing.parent.exists())
        self.commands.assert_not_called()

    def test_retained_parent_sizes_include_deleted_child_and_measure_actual_remainder(self):
        source = self.write('Library/Developer/Xcode/DerivedData/App/SourcePackages/keep-source', b'source-input')
        generated = self.write('Library/Developer/Xcode/DerivedData/App/SourcePackages/DerivedData/Build/generated.o', b'regeneratable-cache')
        self.request['verified_regeneratable_paths'] = [{
            'path': str(generated.parent), 'reason': 'Fixture generated output',
            'rebuild_command': 'fixture-rebuild-generated-output',
        }]
        plan = self.plan()
        retained = self.assert_retained(plan, source.parent, 'input_or_source_cache_requires_explicit_retrieval_evidence')
        self.assertEqual(retained['category'], 'verified-regeneratable')
        self.assertEqual(retained['before']['logical_bytes'], len(b'source-input') + len(b'regeneratable-cache'))
        self.assertEqual(retained['before']['files'], 2)
        self.assertIn(str(generated.parent), [row['path'] for row in plan['candidates']])
        code, events = self.run_clean(plan)
        self.assertEqual(code, 1)
        self.assertEqual(events[-1]['status'], 'partial')
        actual_after = next(row['after'] for row in events[-1]['retained_after'] if row['path'] == str(source.parent))
        self.assertEqual(actual_after['logical_bytes'], len(b'source-input'))
        self.assertEqual(actual_after['files'], 1)
        self.assertEqual(actual_after, cleanup.tree(source.parent, self.uid, protect=False)[0])
        self.assertEqual(source.read_bytes(), b'source-input')
        self.assertFalse(generated.exists())
        self.commands.assert_not_called()

    def test_protected_inside_candidate_preserves_candidate(self):
        marker = self.write('Library/Developer/Xcode/DerivedData/App/Build/important-input', b'input')
        self.request['protected_paths'].append(str(marker))
        plan = self.plan()
        self.assertEqual(plan['candidates'], [])
        self.assert_retained(plan, self.build, 'overlaps_protected_path')
        code, events = self.run_clean(plan)
        self.assertEqual(code, 1)
        self.assertEqual(events[-1]['status'], 'partial')
        self.assertEqual(marker.read_bytes(), b'input')

    def test_protected_change_blocks_before_deletion(self):
        plan = self.plan()
        self.sentinel_paths[0].write_bytes(b'changed-registration')
        code, events = self.run_clean(plan)
        self.assertEqual(code, 1)
        self.assertEqual(events[-1]['error'], 'protected_changed_before_clean')
        self.assertFalse(events[-1]['protected_check']['unchanged'])
        self.assertTrue(self.build.exists())

    def test_root_is_rejected(self):
        plan = self.plan()
        with mock.patch.object(cleanup.os, 'geteuid', return_value=0):
            self.assert_blocked(plan, self.receipt(plan), 'clean_requires_ci_uid_not_root')

    def test_wrong_effective_owner_is_rejected(self):
        plan = self.plan()
        with mock.patch.object(cleanup.os, 'geteuid', return_value=self.uid + 1):
            self.assert_blocked(plan, self.receipt(plan), 'clean_requires_ci_uid_not_root')

    def test_receipt_target_replacement_is_rejected(self):
        plan = self.plan()
        receipt = self.receipt(plan)
        receipt['target']['ci_generated_uid'] = '11234567-89ab-cdef-0123-456789abcdef'
        self.assert_blocked(plan, receipt, 'receipt_identity_mismatch')

    def test_stale_future_and_incomplete_receipts_are_rejected(self):
        plan = self.plan()
        for field, update, error in [
            ('remote', {'checked_at': (dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=121)).isoformat()}, 'stale_observation'),
            ('local', {'checked_at': (dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=1)).isoformat()}, 'stale_observation'),
            ('remote', {'complete': False}, 'remote_not_idle'),
            ('remote', {'active_runs': 1}, 'remote_not_idle'),
            ('remote', {'queued_runs': 1}, 'remote_not_idle'),
            ('remote', {'queued_runs': False}, 'remote_not_idle'),
            ('local', {'observation_complete': False}, 'local_not_quiescent'),
            ('local', {'other_runners_absent': False}, 'local_not_quiescent'),
            ('local', {'shared_users_absent': False}, 'local_not_quiescent'),
        ]:
            with self.subTest(field=field, update=update):
                receipt = self.receipt(plan)
                receipt[field].update(update)
                self.assert_blocked(plan, receipt, error)

    def test_missing_maintenance_confirmation_blocks(self):
        plan = self.plan()
        receipt = self.receipt(plan)
        receipt['maintenance_window_confirmed'] = False
        self.assert_blocked(plan, receipt, 'maintenance_window_not_confirmed')

    def test_runner_state_receipt_requires_valid_restore_obligation(self):
        plan = self.plan()
        for state in [
            {},
            {'before': 'online', 'restore': 'pending', 'stopped_by_this_invocation': False},
            {'before': 'online', 'restore': 'not_needed', 'stopped_by_this_invocation': True},
            {'before': 'stopped', 'restore': 'pending', 'stopped_by_this_invocation': False},
        ]:
            with self.subTest(state=state):
                receipt = self.receipt(plan)
                receipt['runner_state'] = state
                self.assert_blocked(plan, receipt, 'invalid_runner_state')
        receipt = self.receipt(plan)
        receipt['runner_state'] = {'before': 'stopped', 'restore': 'not_needed', 'stopped_by_this_invocation': False}
        code, events = self.run_clean(plan, receipt)
        self.assertEqual(code, 0)
        self.assertEqual(events[-1]['runner_state'], receipt['runner_state'])

    def test_busy_process_blocks_before_deletion(self):
        plan = self.plan()
        self.processes.return_value = [{'name': 'Runner.Worker', 'pid': 98765}]
        self.assert_blocked(plan, self.receipt(plan), 'busy_process')

    def test_candidate_plan_tampering_does_not_grant_deletion(self):
        plan = self.plan()
        arbitrary = self.write('important/custom-directory/input', b'keep').parent
        forged = copy.deepcopy(plan)
        forged['candidates'][0]['path'] = str(arbitrary)
        self.assert_blocked(forged, self.receipt(forged), 'plan_changed')
        self.assertEqual((arbitrary / 'input').read_bytes(), b'keep')

    def test_scope_complete_tampering_cannot_forge_success(self):
        self.write('Library/Developer/Xcode/DerivedData/App/Build/Logs/step.log', b'evidence')
        sibling = self.write('Library/Developer/Xcode/DerivedData/App/ModuleCache.noindex/module', b'cache').parent
        plan = self.plan()
        self.assertFalse(plan['scope_complete'])
        forged = copy.deepcopy(plan)
        forged['scope_complete'] = True
        self.assert_blocked(forged, self.receipt(forged), 'plan_changed')
        self.assertTrue(sibling.exists())
        # The unchanged plan still deletes its safe sibling and reports partial.
        code, events = self.run_clean(plan)
        self.assertEqual(code, 1)
        self.assertEqual(events[-1]['status'], 'partial')
        self.assertFalse(sibling.exists())

    def test_retained_report_tampering_is_rejected_before_deletion(self):
        self.write('Library/Developer/Xcode/DerivedData/App/Build/Logs/step.log', b'evidence')
        sibling = self.write('Library/Developer/Xcode/DerivedData/App/ModuleCache.noindex/module', b'cache').parent
        plan = self.plan()
        self.assertTrue(plan['retained'])
        for alteration in ['remove', 'reason', 'path']:
            with self.subTest(alteration=alteration):
                forged = copy.deepcopy(plan)
                if alteration == 'remove':
                    forged['retained'] = []
                else:
                    forged['retained'][0][alteration] = 'forged-retention-detail'
                self.assert_blocked(forged, self.receipt(forged), 'plan_changed')
                self.assertTrue(sibling.exists())

    def test_retained_report_has_stable_order_and_deduplicates_missing_simulators(self):
        missing = {'udid': '11234567-89ab-cdef-0123-456789abcdef',
                   'name': 'Missing disposable fixture', 'runtime': 'fixture-runtime',
                   'disposable': True, 'regeneration_evidence': 'fixture regeneration command'}
        self.request['simulators'] = [missing, copy.deepcopy(missing)]
        self.write('Library/Developer/Xcode/DerivedData/Zulu/Build/evidence/result', b'evidence')
        self.write('Library/Developer/Xcode/DerivedData/Alpha/Build/Logs/result.log', b'evidence')
        with mock.patch.object(cleanup, 'simulator_inventory', return_value=({}, {})):
            first = self.plan()['retained']
            second = self.plan()['retained']
        self.assertEqual(first, second)
        self.assertEqual(sum(row['path'] == missing['udid'] for row in first), 1)
        self.assertEqual([row['path'] for row in first], sorted(row['path'] for row in first))
        self.commands.assert_not_called()

    def test_target_replacement_must_match_original_request(self):
        plan = self.plan()
        plan['target']['runner_id'] += 1
        self.assert_blocked(plan, self.receipt(plan), 'invalid_plan')

    def test_changed_candidate_fingerprint_blocks(self):
        plan = self.plan()
        (self.build / 'object.o').write_bytes(b'new-build-output')
        self.assert_blocked(plan, self.receipt(plan), 'plan_changed')

    def test_symlink_candidate_and_ancestor_cannot_escape(self):
        external = Path(self.temp.name) / 'outside'
        external.mkdir()
        (external / 'keep').write_bytes(b'outside')
        REAL_RMTREE(self.build)
        self.build.symlink_to(external, target_is_directory=True)
        self.request['verified_regeneratable_paths'] = [{
            'path': str(self.build), 'reason': 'Fixture path must still reject symlinks',
            'rebuild_command': 'fixture-rebuild',
        }]
        plan = self.plan()
        self.assertEqual(plan['candidates'], [])
        retained = self.assert_retained(plan, self.build, 'symlink_ancestor')
        self.assertIsNone(retained['before'])
        code, events = self.run_clean(plan)
        self.assertEqual(code, 1)
        self.assertEqual(events[-1]['status'], 'partial')
        self.assertIsNone(next(row['after'] for row in events[-1]['retained_after'] if row['path'] == str(self.build)))
        self.assertEqual((external / 'keep').read_bytes(), b'outside')
        with self.assertRaisesRegex(cleanup.Refusal, 'symlink_ancestor'):
            cleanup.checked_path(self.build, self.home, self.uid)

    def test_symlink_inside_candidate_does_not_delete_referent(self):
        outside = Path(self.temp.name) / 'outside-input'
        outside.write_bytes(b'keep-external')
        (self.build / 'link').symlink_to(outside)
        self.assertEqual(self.run_clean()[0], 0)
        self.assertEqual(outside.read_bytes(), b'keep-external')

    def test_candidate_owner_and_mount_are_checked(self):
        original = Path.lstat
        for mutation, expected in [('st_uid', 'wrong_owner'), ('st_dev', 'different_mount')]:
            with self.subTest(mutation=mutation):
                def altered(path, *args, **kwargs):
                    result = original(path, *args, **kwargs)
                    if path == self.build:
                        values = {name: getattr(result, name) for name in dir(result) if name.startswith('st_')}
                        values[mutation] += 1
                        return SimpleNamespace(**values)
                    return result
                with mock.patch.object(Path, 'lstat', altered):
                    with self.assertRaisesRegex(cleanup.Refusal, expected):
                        cleanup.checked_path(self.build, self.home, self.uid)
        self.assertTrue(self.build.exists())

    def test_process_appearing_mid_run_stops_remaining_candidates(self):
        sibling = self.write('Library/Developer/Xcode/DerivedData/App/ModuleCache.noindex/mod', b'cache').parent
        plan = self.plan()
        # Receipt, fresh inventory, first candidate, second candidate.
        self.processes.side_effect = [[], [], [], [{'name': 'xcodebuild', 'pid': 98765}]]
        code, events = self.run_clean(plan)
        self.assertEqual(code, 1)
        entries = [e for e in events if e['event'] == 'entry']
        self.assertEqual([e['status'] for e in entries], ['deleted', 'skipped'])
        self.assertEqual(entries[-1]['error'], 'busy_process')
        self.assertFalse(self.build.exists())
        self.assertTrue(sibling.exists())
        self.assertEqual(events[-1]['status'], 'partial')

    def test_partial_unlink_failure_requires_fresh_plan_before_retry(self):
        self.write('Library/Developer/Xcode/DerivedData/App/Build/other.o', b'other')
        plan = self.plan()
        def partial(path, *args, **kwargs):
            if path == 'other.o':
                raise OSError('fixture interruption')
            return REAL_UNLINK(path, *args, **kwargs)
        with mock.patch.object(cleanup.os, 'unlink', side_effect=partial):
            code, events = self.run_clean(plan)
        self.assertEqual(code, 1)
        entry = next(e for e in events if e['event'] == 'entry')
        self.assertEqual(entry['status'], 'failed')
        self.assertEqual(entry['error'], 'OSError')
        self.assertEqual(entry['after']['logical_bytes'], len(b'other'))
        self.assertEqual(events[-1]['status'], 'partial')
        self.assert_blocked(plan, self.receipt(plan), 'plan_changed')
        self.assertEqual(self.run_clean()[0], 0)
        self.assertFalse(self.build.exists())

    def assert_replacement_preserved(self, callback, important, original):
        plan = self.plan()
        code, events = self.run_clean(plan, output=callback)
        self.assertEqual(code, 1)
        self.assertEqual(events[-1]['status'], 'partial')
        self.assertTrue(events[-1]['protected_check']['unchanged'])
        entry = next(e for e in events if e['event'] == 'entry')
        self.assertEqual(entry['error'], 'target_changed')
        self.assertEqual(important.read_bytes(), b'UNPLANNED-IMPORTANT-INPUT')
        self.assertEqual(original.read_bytes(), b'compiled-output')
        self.commands.assert_not_called()

    def test_entry_started_candidate_replacement_preserves_unplanned_input(self):
        saved = self.build.with_name('Build-planned-original')
        important = self.build / 'UNPLANNED-IMPORTANT-INPUT'
        def replace(row):
            if row['event'] == 'entry_started':
                self.build.rename(saved)
                self.build.mkdir()
                important.write_bytes(b'UNPLANNED-IMPORTANT-INPUT')
        self.assert_replacement_preserved(replace, important, saved / 'object.o')

    def test_entry_started_ancestor_replacement_preserves_unplanned_input(self):
        parent = self.build.parent
        saved = parent.with_name('App-planned-original')
        important = self.build / 'UNPLANNED-IMPORTANT-INPUT'
        def replace(row):
            if row['event'] == 'entry_started':
                parent.rename(saved)
                self.build.mkdir(parents=True)
                important.write_bytes(b'UNPLANNED-IMPORTANT-INPUT')
        self.assert_replacement_preserved(replace, important, saved / 'Build/object.o')

    def test_entry_started_nested_directory_replacement_preserves_unplanned_input(self):
        nested = self.build / 'nested'
        nested.mkdir()
        (self.build / 'object.o').rename(nested / 'object.o')
        saved = self.build / 'nested-planned-original'
        important = nested / 'UNPLANNED-IMPORTANT-INPUT'
        def replace(row):
            if row['event'] == 'entry_started':
                nested.rename(saved)
                nested.mkdir()
                important.write_bytes(b'UNPLANNED-IMPORTANT-INPUT')
        self.assert_replacement_preserved(replace, important, saved / 'object.o')

    def test_explicit_cache_below_failed_run_evidence_is_rejected(self):
        self.request['warm_state_namespace'] = 'fixture-project'
        important = self.write(self.warm / 'evidence/failed-run/DerivedData/Build/input', b'evidence-input')
        self.request['verified_regeneratable_paths'] = [{
            'path': str(important.parent), 'reason': 'fixture build output',
            'rebuild_command': 'fixture-rebuild',
        }]
        with self.assertRaisesRegex(cleanup.Refusal, 'unapproved_cache_location'):
            self.plan()
        self.assertEqual(important.read_bytes(), b'evidence-input')
        self.commands.assert_not_called()

    def test_warm_state_discovery_and_explicit_paths_require_matching_namespace(self):
        item = self.write(self.warm / 'job/build/object.o')
        for namespace in [None, 'another-project']:
            with self.subTest(namespace=namespace):
                if namespace is not None:
                    self.request['warm_state_namespace'] = namespace
                plan = self.plan()
                self.assertEqual([row['path'] for row in plan['candidates']], [str(self.build)])
                self.assertEqual(plan['retained'], [])
                with mock.patch.dict(self.request, verified_regeneratable_paths=[{
                        'path': str(item.parent), 'reason': 'fixture output', 'rebuild_command': 'fixture-build'}]):
                    with self.assertRaisesRegex(cleanup.Refusal, 'unapproved_cache_location'):
                        self.plan()
        self.assertEqual(self.run_clean()[0], 0)
        self.assertEqual(item.read_bytes(), b'fixture')

    def test_case_alias_protection_checks_both_directions_and_keeps_siblings_eligible(self):
        self.request['warm_state_namespace'] = 'Fixture-Project'
        actual = self.home / self.warm
        alias = self.home / '.local/state/Fixture-Project/ci-warm-smoke-v1'
        groups = ('protected-file', 'protected-parent', 'protected-root', 'sibling')
        for group in groups:
            self.write(self.warm / group / 'build/input')
        if not alias.exists():
            self.skipTest('Fixture volume is case-sensitive')
        self.request['protected_paths'].extend(map(str, (
            actual / 'protected-file/build/input', actual / 'protected-parent', actual / 'protected-root/build')))
        self.request['verified_regeneratable_paths'] = [
            {'path': str(alias / group / 'build'), 'reason': 'fixture output', 'rebuild_command': 'fixture-build'}
            for group in groups]
        plan = self.plan()
        for group in groups[:-1]:
            self.assert_retained(plan, alias / group / 'build', 'overlaps_protected_path')
        self.assertEqual({row['path'] for row in plan['candidates']}, {str(self.build), str(alias / 'sibling/build')})
        code, events = self.run_clean(plan)
        self.assertEqual(code, 1)
        self.assertTrue(events[-1]['protected_check']['unchanged'])
        for group in groups[:-1]:
            self.assertEqual((actual / group / 'build/input').read_bytes(), b'fixture')
        self.assertFalse((actual / 'sibling/build').exists())

    def test_explicit_warm_cache_name_must_match_actual_directory_entry(self):
        self.request['warm_state_namespace'] = 'fixture-project'
        important = self.write(self.warm / 'source/Build/input')
        alias = important.parent.with_name('build')
        if not alias.exists():
            self.skipTest('Fixture volume is case-sensitive')
        self.request['verified_regeneratable_paths'] = [{
            'path': str(alias), 'reason': 'fixture claim', 'rebuild_command': 'fixture-build'}]
        plan = self.plan()
        self.assert_retained(plan, alias, 'unapproved_cache_location')
        self.assertEqual(self.run_clean(plan)[0], 1)
        self.assertEqual(important.read_bytes(), b'fixture')

    def test_warm_directory_case_change_after_entry_started_preserves_contents(self):
        self.request['warm_state_namespace'] = 'fixture-project'
        cache = self.write(self.warm / 'source/build/input').parent
        renamed = cache.with_name('Build')
        if not renamed.exists():
            self.skipTest('Fixture volume is case-sensitive')
        self.request['verified_regeneratable_paths'] = [{
            'path': str(cache), 'reason': 'fixture output', 'rebuild_command': 'fixture-build'}]

        def rename_entry(row):
            if row['event'] == 'entry_started' and row['path'] == str(cache):
                cache.rename(renamed)

        code, events = self.run_clean(output=rename_entry)
        self.assertEqual(code, 1)
        self.assertTrue(any(row.get('path') == str(cache) and row.get('error') == 'unapproved_cache_location'
                            for row in events))
        self.assertEqual((renamed / 'input').read_bytes(), b'fixture')

    def test_warm_state_invalid_namespace_is_refused(self):
        for name in [None, False, [], '', '.', '..', '.hidden', '/elsewhere', '../escape', 'a/b',
                     'a\\b', 'two words', 'a*', 'a\x00b', 'x' * 256, 'Logs', 'EVIDENCE', 'state',
                     'state.json', 'salvages', 'recoveries', 'cache.xcresult', 'run-coverage']:
            with self.subTest(namespace=name):
                self.request['warm_state_namespace'] = name
                with self.assertRaisesRegex(cleanup.Refusal, 'invalid_warm_state_namespace'):
                    self.plan()
        self.assertTrue(self.build.exists())

    def test_warm_state_namespace_does_not_supply_a_deriveddata_ancestor(self):
        self.request['warm_state_namespace'] = 'DerivedData'
        item = self.write('.local/state/DerivedData/ci-warm-smoke-v1/source/Build/input')
        self.request['verified_regeneratable_paths'] = [{
            'path': str(item.parent), 'reason': 'fixture claim', 'rebuild_command': 'fixture-build'}]
        with self.assertRaisesRegex(cleanup.Refusal, 'unapproved_cache_location'):
            self.plan()
        self.assertTrue(item.exists())

    def test_warm_state_symlink_namespace_is_refused(self):
        self.request['warm_state_namespace'] = 'fixture-project'
        outside = self.write('other-project/ci-warm-smoke-v1/job/build/object.o')
        link = self.home / self.warm.parent
        link.parent.mkdir(parents=True)
        link.symlink_to(self.home / 'other-project', target_is_directory=True)
        with self.assertRaisesRegex(cleanup.Refusal, 'symlink_ancestor'):
            self.plan()
        self.assertEqual(outside.read_bytes(), b'fixture')

    def test_warm_state_protected_content_survives_explicit_rebuild_evidence(self):
        self.request['warm_state_namespace'] = 'fixture-project'
        state = self.write(self.warm / 'job/build/state/metadata')
        self.request['verified_regeneratable_paths'] = [{
            'path': str(state.parents[1]), 'reason': 'fixture output', 'rebuild_command': 'fixture-build'}]
        plan = self.plan()
        self.assert_retained(plan, state.parents[1], 'contains_evidence')
        self.assertEqual(self.run_clean(plan)[0], 1)
        self.assertEqual(state.read_bytes(), b'fixture')

    def test_clean_recomputes_namespace_for_verified_warm_state_build(self):
        self.request['warm_state_namespace'] = 'fixture-project'
        cache = self.write(self.warm / 'job/build/object.o').parent
        self.request['verified_regeneratable_paths'] = [{
            'path': str(cache), 'reason': 'fixture output', 'rebuild_command': 'fixture-build'}]
        plan = self.plan()
        self.assertIn(str(cache), [row['path'] for row in plan['candidates']])
        altered = copy.deepcopy(plan)
        del altered['request']['warm_state_namespace']
        self.assert_blocked(altered, self.receipt(altered), 'unapproved_cache_location')
        self.assertTrue(cache.exists())
        self.assertEqual(self.run_clean(plan)[0], 0)
        self.assertFalse(cache.exists())

    def test_second_run_with_original_plan_is_blocked_and_fresh_empty_plan_succeeds(self):
        plan = self.plan()
        self.assertEqual(self.run_clean(plan)[0], 0)
        code, events = self.run_clean(plan)
        self.assertEqual(code, 1)
        self.assertEqual(events[-1]['error'], 'plan_changed')
        self.assertFalse(any(e['event'] == 'entry_started' for e in events))
        fresh = self.plan()
        self.assertEqual(fresh['candidates'], [])
        self.assertEqual(self.run_clean(fresh)[0], 0)

    def test_keyboard_interrupt_after_entry_started_still_emits_finish(self):
        def interrupt(row):
            if row['event'] == 'entry_started':
                raise KeyboardInterrupt()
        code, events = self.run_clean(output=interrupt)
        self.assertEqual(code, 1)
        self.assertEqual(events[-1]['status'], 'partial')
        self.assertEqual(events[-1]['error'], 'interrupted')
        self.assertTrue(events[-1]['protected_check']['unchanged'])
        self.assertTrue(self.build.exists())
        self.assertEqual([e['event'] for e in events], ['begin', 'entry_started', 'finish'])

    def test_simulator_identity_change_never_runs_simctl(self):
        REAL_RMTREE(self.build)
        udid = '11234567-89ab-cdef-0123-456789abcdef'
        device = self.write('Library/Developer/CoreSimulator/Devices/' + udid + '/data/file', b'device').parents[1]
        item = {'udid': udid, 'name': 'Disposable fixture', 'runtime': 'fixture-runtime',
                'disposable': True, 'regeneration_evidence': 'fixture rebuild command'}
        self.request['simulators'] = [item]
        identity = dict(item, state='Shutdown')
        changed = dict(identity, runtime='different-runtime')
        # Initial preview, recomputation, final identity check immediately before delete.
        with mock.patch.object(cleanup, 'simulator_inventory', side_effect=[({udid: identity}, {}), ({udid: identity}, {}), ({udid: changed}, {})]):
            plan = self.plan()
            code, events = self.run_clean(plan)
        self.assertEqual(code, 1)
        self.assertEqual(plan['candidates'][0]['category'], 'simulator')
        entry = next(e for e in events if e['event'] == 'entry')
        self.assertEqual(entry['error'], 'simulator_changed')
        self.assertTrue(device.exists())
        self.commands.assert_not_called()

    def job_cache_paths(self):
        return [
            'actions-runners/repository/_work/_temp/job/source/tests/fixtures/DerivedData/Build',
            str(self.warm / 'job/DerivedData/Build'),
            'actions-runners/repository/_work/repository/repository/.work-tmp/job/DerivedData/Build',
        ]

    def test_unverified_job_cache_names_preserve_inputs_in_preview_and_clean(self):
        self.request['warm_state_namespace'] = 'fixture-project'
        inputs = [self.write(path + '/important-input', b'UNPLANNED-IMPORTANT-INPUT')
                  for path in self.job_cache_paths()]
        request_file = Path(self.temp.name) / 'request.json'
        request_file.write_text(json.dumps(self.request))
        original_fingerprint = cleanup.tree(self.home, self.uid, protect=False)[1]
        stdout = io.StringIO()
        with mock.patch.object(sys, 'argv', ['cleanup_caches.py', 'preview', '--request', str(request_file)]), contextlib.redirect_stdout(stdout):
            result = cleanup.main()
        preview = [json.loads(line) for line in stdout.getvalue().splitlines()]
        self.assertEqual(result, 0)
        self.assertEqual(cleanup.tree(self.home, self.uid, protect=False)[1], original_fingerprint)
        plan = preview[0]['plan']
        preview_after = {row['path']: row['after'] for row in preview[-1]['retained_after']}
        self.assertFalse(plan['scope_complete'])
        for important in inputs:
            with self.subTest(path=str(important)):
                self.assertNotIn(str(important.parent), [row['path'] for row in plan['candidates']])
                retained = self.assert_retained(plan, important.parent, 'job_cache_requires_regeneration_evidence')
                self.assertEqual(retained['before']['logical_bytes'], len(b'UNPLANNED-IMPORTANT-INPUT'))
                self.assertEqual(retained['before']['files'], 1)
                self.assertEqual(preview_after[str(important.parent)], retained['before'])
                self.assertEqual(important.read_bytes(), b'UNPLANNED-IMPORTANT-INPUT')
        code, events = self.run_clean(plan)
        self.assertEqual(code, 1)
        self.assertEqual(events[-1]['status'], 'partial')
        for important in inputs:
            self.assertEqual(important.read_bytes(), b'UNPLANNED-IMPORTANT-INPUT')
        self.assertFalse(self.build.exists())
        self.commands.assert_not_called()

    def test_job_cache_requires_explicit_regeneration_evidence_to_be_deleted(self):
        self.request['warm_state_namespace'] = 'fixture-project'
        caches = [self.write(path + '/regeneratable-output', b'fixture-generated-cache').parent
                  for path in self.job_cache_paths()]
        initial = self.plan()
        self.assertFalse(initial['scope_complete'])
        for cache in caches:
            self.assertNotIn(str(cache), [row['path'] for row in initial['candidates']])
        self.request['verified_regeneratable_paths'] = [
            {'path': str(cache), 'reason': 'Disposable fixture-generated build output',
             'rebuild_command': 'fixture-regenerate-build-output'} for cache in caches
        ]
        plan = self.plan()
        self.assertTrue(plan['scope_complete'])
        for cache in caches:
            self.assertIn(str(cache), [row['path'] for row in plan['candidates']])
            self.assertFalse(any(row['path'] == str(cache) for row in plan['retained']))
        code, events = self.run_clean(plan)
        self.assertEqual(code, 0)
        self.assertEqual(events[-1]['status'], 'success')
        for cache in caches:
            self.assertFalse(cache.exists())
        self.assertTrue(events[-1]['protected_check']['unchanged'])
        self.commands.assert_not_called()

    def test_verified_cache_requires_rebuild_evidence(self):
        source = self.write('Library/Developer/Xcode/DerivedData/App/SourcePackages/checkouts/source', b'input').parents[1]
        self.assertFalse(any(c['path'] == str(source) for c in self.plan()['candidates']))
        self.request['verified_regeneratable_paths'] = [{'path': str(source), 'reason': 'download again', 'rebuild_command': ''}]
        with self.assertRaisesRegex(cleanup.Refusal, 'missing_retrieval_evidence'):
            self.plan()
        self.assertTrue(source.exists())

    def test_unapproved_explicit_path_cannot_be_deleted(self):
        source = self.write('workspace/.build/input', b'source').parent
        self.request['verified_regeneratable_paths'] = [{'path': str(source), 'reason': 'purge', 'rebuild_command': 'fixture'}]
        with self.assertRaisesRegex(cleanup.Refusal, 'unapproved_cache_location'):
            self.plan()
        self.assertTrue(source.exists())

    def test_direct_account_identity_verification_rejects_generated_uid_change(self):
        target = cleanup.target_identity(self.request)
        account = SimpleNamespace(pw_uid=self.uid, pw_dir=str(self.home))
        results = [subprocess.CompletedProcess([], 0, 'staff\n', ''),
                   subprocess.CompletedProcess([], 0, 'GeneratedUID: 11234567-89ab-cdef-0123-456789abcdef\n', '')]
        with mock.patch.object(cleanup.pwd, 'getpwnam', return_value=account), mock.patch.object(cleanup.sys, 'platform', 'darwin'):
            self.commands.side_effect = results
            with self.assertRaisesRegex(cleanup.Refusal, 'generated_uid_mismatch'):
                REAL_VERIFY_ACCOUNT(target)

    def test_direct_account_identity_verification_rejects_owner_or_admin(self):
        target = cleanup.target_identity(self.request)
        with mock.patch.object(cleanup.pwd, 'getpwnam', return_value=SimpleNamespace(pw_uid=self.uid + 1, pw_dir=str(self.home))):
            with self.assertRaisesRegex(cleanup.Refusal, 'account_mismatch'):
                REAL_VERIFY_ACCOUNT(target)
        with mock.patch.object(cleanup.pwd, 'getpwnam', return_value=SimpleNamespace(pw_uid=self.uid, pw_dir=str(self.home))), mock.patch.object(cleanup.sys, 'platform', 'darwin'):
            self.commands.side_effect = [subprocess.CompletedProcess([], 0, 'staff admin\n', '')]
            with self.assertRaisesRegex(cleanup.Refusal, 'standard_ci_account_required'):
                REAL_VERIFY_ACCOUNT(target)

    def test_process_observation_failure_and_malformed_rows_fail_closed(self):
        for result, expected in [
            (subprocess.CompletedProcess([], 1, '', ''), 'process_observation_failed'),
            (subprocess.CompletedProcess([], 0, 'incomplete\n', ''), 'incomplete_process_observation'),
        ]:
            with self.subTest(expected=expected):
                self.commands.side_effect = [result]
                with mock.patch.object(cleanup, 'processes', PROCESS_OBSERVER):
                    with self.assertRaisesRegex(cleanup.Refusal, expected):
                        cleanup.processes(self.uid)


# Store the real observer despite the per-test default patch.
PROCESS_OBSERVER = cleanup.processes

if __name__ == '__main__':
    unittest.main()
