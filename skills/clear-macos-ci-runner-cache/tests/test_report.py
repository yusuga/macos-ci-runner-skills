"""Deterministic report tests: fixture journals only; no runner/cache operations."""

import copy
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest


SPEC = importlib.util.spec_from_file_location(
    "render_report", Path(__file__).resolve().parents[1] / "scripts" / "render_report.py")
reporter = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(reporter)


def size(logical=100, allocated=128, files=2):
    return {"logical_bytes": logical, "allocated_bytes": allocated, "files": files}


def fixture(mode="clean", free_after=900):
    before = size()
    return [
        {"event": "begin", "mode": mode, "plan": {
            "version": 1, "scope_complete": True, "created_at": "2026-11-15T00:00:00Z",
            "target": {"ci_user": "fixture", "ci_uid": 501, "home": "/fixture",
                       "runner_root": "/fixture/runner"},
            "candidates": [{"path": "/fixture/cache", "category": "derived_data",
                            "reason": "selected", "before": before, "identity": {}}],
            "retained": [{"path": "/fixture/toolchains", "reason": "protected toolchain"}],
            "protected": [{"path": "/fixture/runner/.credentials", "sha256": "abc"}],
            "disk_before": {"free_bytes": 800, "total_bytes": 1000}}},
        {"event": "entry", "path": "/fixture/cache",
         "status": "deleted" if mode == "clean" else "would_delete",
         "before": before, "after": size(0, 0, 0) if mode == "clean" else before},
        {"event": "finish", "status": "success",
         "finished_at": "2026-11-15T00:01:00Z",
         "runner_state": ({"before": "stopped", "stopped_by_this_invocation": False, "restore": "not_needed"}
                          if mode == "clean" else {"restore": "not_applicable"}),
         "disk_after": {"free_bytes": free_after, "total_bytes": 1000},
         "protected_check": {"unchanged": True, "changed": []}}
    ]


def encode(events):
    return ("\n".join(json.dumps(event, ensure_ascii=False) for event in events) + "\n").encode()


class ReportTests(unittest.TestCase):
    def report(self, events):
        return reporter.build_report(encode(events))

    def test_clean_compares_separate_observations_and_categories(self):
        result = self.report(fixture())
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["summary"]["before_known"], size())
        self.assertEqual(result["summary"]["after_known"], size(0, 0, 0))
        self.assertEqual(result["summary"]["after_unknown_count"], 0)
        self.assertEqual(result["summary"]["deleted_allocated_bytes"], 128)
        self.assertEqual(result["disk_free_delta_bytes"], 100)
        self.assertEqual(result["categories"]["derived_data"], result["summary"])
        self.assertEqual(result["retained"][0]["reason"], "protected toolchain")
        self.assertTrue(result["protected_check"]["unchanged"])
        self.assertEqual(result["runner_state_after"]["restore"], "not_needed")
        self.assertEqual(result["created_at"], "2026-11-15T00:00:00Z")
        self.assertEqual(result["finished_at"], "2026-11-15T00:01:00Z")
        delta = {"logical_bytes": 100, "allocated_bytes": 128}
        self.assertEqual(result["entries"][0]["before_after_difference"], delta)
        self.assertEqual(result["summary"]["before_after_difference"], delta)
        self.assertEqual(result["categories"]["derived_data"]["before_after_difference"], delta)

    def test_zero_and_negative_disk_gain_are_not_deletion_failure(self):
        for free_after, expected in ((800, 0), (700, -100)):
            with self.subTest(free_after=free_after):
                result = self.report(fixture(free_after=free_after))
                self.assertEqual(result["disk_free_delta_bytes"], expected)
                self.assertEqual(result["status"], "success")
                self.assertEqual(result["summary"]["deleted_allocated_bytes"], 128)

    def test_preview_has_no_deleted_total_or_inferred_lifecycle(self):
        events = fixture("preview", 800)
        del events[2]["runner_state"]
        result = self.report(events)
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["summary"]["deleted_allocated_bytes"], 0)
        self.assertEqual(result["summary"]["after_known"], size())
        text = reporter.render_markdown(result)
        self.assertIn("実削除や runner の停止・復帰を示しません", text)
        self.assertIn("処理後: 未確認", text)

    def test_interrupt_keeps_completed_entries_and_marks_unprocessed_unknown(self):
        events = fixture()
        other = copy.deepcopy(events[0]["plan"]["candidates"][0])
        other["path"] = "/fixture/other"
        events[0]["plan"]["candidates"].append(other)
        result = self.report(events[:2])
        self.assertEqual(result["completion"], "interrupted")
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["entries"][0]["status"], "deleted")
        self.assertEqual(result["entries"][1]["status"], "not_attempted")
        self.assertEqual(result["summary"]["before_known"], size(200, 256, 4))
        self.assertEqual(result["summary"]["after_unknown_count"], 1)
        self.assertIsNone(result["disk_after"])
        self.assertIsNone(result["summary"]["before_after_difference"])
        self.assertIsNone(result["entries"][1]["before_after_difference"])
        self.assertIsNone(result["categories"]["derived_data"]["before_after_difference"])

    def test_truncated_final_json_keeps_evidence(self):
        raw = encode(fixture()[:2]) + b'{"event":"finish"'
        result = reporter.build_report(raw)
        self.assertEqual(result["completion"], "interrupted")
        self.assertEqual(result["summary"]["deleted_allocated_bytes"], 128)
        self.assertIn("invalid_json", {issue["code"] for issue in result["issues"]})

    def test_started_unfinished_is_distinct_from_not_attempted(self):
        events = fixture()
        other = copy.deepcopy(events[0]["plan"]["candidates"][0])
        other["path"] = "/fixture/other"
        events[0]["plan"]["candidates"].append(other)
        started = {"event": "entry_started", "path": "/fixture/cache", "before": size()}
        result = self.report([events[0], started])
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["completion"], "interrupted")
        self.assertEqual([row["status"] for row in result["entries"]], ["interrupted", "not_attempted"])
        self.assertEqual(result["summary"]["after_unknown_count"], 2)
        self.assertEqual(result["summary"]["deleted_allocated_bytes"], 0)
        result = self.report([events[0], started, events[1], events[2]])
        self.assertEqual(result["entries"][0]["status"], "deleted")
        self.assertEqual(result["summary"]["deleted_allocated_bytes"], 128)

    def test_unknown_duplicate_late_and_inconsistent_starts_never_succeed(self):
        begin, entry, finish = fixture()
        started = {"event": "entry_started", "path": "/fixture/cache", "before": size()}
        cases = [
            [begin, dict(started, path="/unknown"), entry, finish],
            [begin, started, started, entry, finish],
            [begin, entry, started, finish],
            [begin, dict(started, before=size(101)), entry, finish],
            [begin, started, finish],
            [begin, entry, finish, started],
        ]
        for events in cases:
            with self.subTest(events=events):
                self.assertEqual(self.report(events)["status"], "partial")
        result = self.report([begin, started, entry, finish])
        self.assertEqual(result["status"], "success")
        preview = fixture("preview")
        self.assertEqual(self.report([preview[0], started] + preview[1:])["status"], "partial")

    def test_corruption_even_after_finish_is_partial(self):
        result = reporter.build_report(encode(fixture()) + b'broken')
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["completion"], "interrupted")

    def test_unknown_duplicate_and_order_events_never_succeed(self):
        baseline = fixture()
        cases = [
            [baseline[0], {"event": "mystery"}] + baseline[1:],
            baseline[:2] + [baseline[1], baseline[2]],
            [baseline[0], dict(baseline[1], path="/unplanned"), baseline[2]],
            [baseline[0], dict(baseline[1], status="maybe"), baseline[2]],
            [baseline[0], dict(baseline[1], status=[]), baseline[2]],
            [baseline[1], baseline[0], baseline[2]],
            baseline + [baseline[1]],
            baseline + [baseline[2]],
            [baseline[0], baseline[0]] + baseline[1:],
        ]
        for events in cases:
            with self.subTest(events=events):
                self.assertEqual(self.report(events)["status"], "partial")
        duplicate = self.report(baseline[:2] + [baseline[1], baseline[2]])
        self.assertEqual(duplicate["summary"]["deleted_allocated_bytes"], 128)

    def test_missing_and_malformed_plan_cannot_be_success(self):
        for raw in (b"", b"[]\n", b'{"event":"begin"}\n', b"\xff\n"):
            with self.subTest(raw=raw):
                self.assertEqual(reporter.build_report(raw)["status"], "partial")
        for key, value in (("version", 2), ("candidates", {}), ("retained", {}),
                           ("protected", "bad"), ("target", "bad")):
            events = fixture()
            events[0]["plan"][key] = value
            self.assertEqual(self.report(events)["status"], "partial")

    def test_duplicate_plan_paths_are_not_double_counted(self):
        events = fixture()
        events[0]["plan"]["candidates"] *= 2
        result = self.report(events)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["summary"]["before_known"], size())

    def test_invalid_size_modes_and_inconsistent_measurements(self):
        for field, value in (("before", size(-1)), ("after", size(files=True)),
                             ("before", size(101)), ("after", size(1, 0, 0)),
                             ("after", None), ("status", "would_delete")):
            events = fixture()
            events[1][field] = value
            self.assertEqual(self.report(events)["status"], "partial")
        events = fixture("preview")
        events[1]["after"] = size(0, 0, 0)
        self.assertEqual(self.report(events)["status"], "partial")
        events = fixture()
        events[1]["before"] = size(101)
        self.assertEqual(self.report(events)["summary"]["deleted_allocated_bytes"], 0)

    def test_failed_and_changed_candidates_keep_actual_remaining_size(self):
        events = fixture()
        events[1].update(status="skipped", after=size(150, 180, 3), error="target_changed")
        events[2]["status"] = "partial"
        result = self.report(events)
        self.assertEqual(result["summary"]["before_known"], size())
        self.assertEqual(result["summary"]["after_known"], size(150, 180, 3))
        self.assertEqual(result["summary"]["deleted_allocated_bytes"], 0)
        events[1].update(status="failed", after=None, error="permission_denied")
        result = self.report(events)
        self.assertEqual(result["summary"]["after_unknown_count"], 1)

    def test_success_finish_cannot_hide_failed_or_missing_entries(self):
        events = fixture()
        events[1].update(status="failed", after=None)
        self.assertEqual(self.report(events)["status"], "partial")
        events = fixture()
        self.assertEqual(self.report([events[0], events[2]])["status"], "partial")
        events = fixture()
        events[1].update(status="skipped", after=size(), error="target_changed")
        self.assertEqual(self.report(events)["status"], "partial")

    def test_clean_requires_confirmed_scope_and_runner_restoration(self):
        for restore in (None, {}, {"restore": "unknown"}, {"restore": "not_applicable"}):
            with self.subTest(restore=restore):
                events = fixture()
                events[2]["runner_state"] = restore
                result = self.report(events)
                self.assertEqual(result["status"], "partial")
                self.assertIn("runner_restore_unconfirmed", {issue["code"] for issue in result["issues"]})
        for restore in ("verified_online", "not_needed"):
            events = fixture()
            events[2]["runner_state"] = {"restore": restore,
                                         "before": "online" if restore == "verified_online" else "stopped",
                                         "stopped_by_this_invocation": restore == "verified_online"}
            self.assertEqual(self.report(events)["status"], "success")
        events = fixture()
        events[0]["plan"]["scope_complete"] = False
        result = self.report(events)
        self.assertEqual(result["status"], "partial")
        self.assertFalse(result["scope_complete"])
        self.assertIn("scope_incomplete", {issue["code"] for issue in result["issues"]})
        events[0]["mode"] = "preview"
        events[1].update(status="would_delete", after=size())
        self.assertEqual(self.report(events)["status"], "success")

    def test_protected_changes_and_invalid_checks_cannot_succeed(self):
        for check in (None, {"unchanged": False, "changed": ["credentials"]},
                      {"unchanged": True, "changed": ["credentials"]}):
            events = fixture()
            events[2]["protected_check"] = check
            self.assertEqual(self.report(events)["status"], "partial")

    def test_disk_mismatch_and_unknown_values_remain_explicit(self):
        events = fixture()
        events[2]["disk_after"] = None
        result = self.report(events)
        self.assertIsNone(result["disk_free_delta_bytes"])
        events[2]["disk_after"] = {"total_bytes": 2000, "free_bytes": 900}
        self.assertEqual(self.report(events)["status"], "partial")
        events[2]["disk_after"] = {"total_bytes": 1000, "free_bytes": 1100}
        self.assertEqual(self.report(events)["status"], "partial")

    def test_runner_events_after_finish_and_latest_result(self):
        events = fixture()
        events[2]["runner_state"] = {"before": "online", "stopped_by_this_invocation": True,
                                     "restore": "pending"}
        events.append({"event": "runner", "state": {"before": "online",
                       "stopped_by_this_invocation": True, "restore": "pending"}})
        result = self.report(events)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["reported_status"], "success")
        events.append({"event": "runner", "state": {"restore": "verified_online"}})
        result = self.report(events)
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["runner_state_after"]["restore"], "verified_online")
        events[-1]["state"]["restore"] = "failed"
        self.assertEqual(self.report(events)["status"], "partial")

    def test_runner_state_contradictions_are_partial(self):
        for changes in ({"before": "stopped", "restore": "verified_online"},
                        {"stopped_by_this_invocation": False, "restore": "verified_online"},
                        {"restore": "not_needed"}):
            events = fixture()
            initial = {"before": "online", "stopped_by_this_invocation": True, "restore": "pending"}
            events[0]["runner_state"] = initial
            events[2]["runner_state"] = initial
            events.append({"event": "runner", "state": changes})
            with self.subTest(changes=changes):
                self.assertEqual(self.report(events)["status"], "partial")
        events = fixture()
        events[0]["runner_state"] = {"before": "stopped", "stopped_by_this_invocation": False}
        self.assertEqual(self.report(events)["status"], "success")

    def test_originally_stopped_runner_cannot_be_restored_online_successfully(self):
        events = fixture()
        initial = {"before": "stopped", "stopped_by_this_invocation": False, "restore": "not_needed"}
        events[0]["runner_state"] = initial
        events[2]["runner_state"] = dict(initial, restore="verified_online")
        result = self.report(events)
        self.assertEqual(result["status"], "partial")
        self.assertIn("runner_restore_state_mismatch", {issue["code"] for issue in result["issues"]})
        for state in ({"restore": "verified_online"},
                      {"before": "online", "stopped_by_this_invocation": False, "restore": "verified_online"},
                      {"restore": "not_needed"}):
            events = fixture()
            events[2]["runner_state"] = state
            with self.subTest(state=state):
                self.assertEqual(self.report(events)["status"], "partial")

    def test_byte_units_exact_values_and_negative_differences(self):
        self.assertEqual(reporter.byte_text(0), "0 B")
        self.assertEqual(reporter.byte_text(128), "128 B")
        self.assertEqual(reporter.byte_text(1024), "1.00 KiB (1,024 B)")
        self.assertEqual(reporter.byte_text(2 ** 30), "1.00 GiB (1,073,741,824 B)")
        self.assertEqual(reporter.byte_text(-2 ** 20), "-1.00 MiB (-1,048,576 B)")
        events = fixture()
        events[1].update(status="skipped", after=size(150, 180, 3))
        events[2]["status"] = "partial"
        result = self.report(events)
        delta = {"logical_bytes": -50, "allocated_bytes": -52}
        self.assertEqual(result["summary"]["before_after_difference"], delta)
        text = reporter.render_markdown(result)
        self.assertIn("2026-11-15T00:00:00Z", text)
        self.assertIn("2026-11-15T00:01:00Z", text)
        self.assertIn("-50 B", text)

    def test_retained_cache_residuals_are_separate_from_cleared_candidates(self):
        events = fixture()
        events[0]["plan"]["retained"] = [
            {"path": "/fixture/Build", "reason": "contains_logs", "category": "build",
             "before": size(1024, 2048, 1)},
            {"path": "/fixture/SwiftPM", "reason": "regeneration_unverified", "category": "swiftpm",
             "before": size(29, 4096, 1)}]
        events[2]["retained_after"] = [
            {"path": "/fixture/Build", "after": size(1024, 2048, 1)},
            {"path": "/fixture/SwiftPM", "after": size(29, 4096, 1)}]
        result = self.report(events)
        self.assertEqual(result["summary"]["after_known"], size(0, 0, 0))
        self.assertEqual(result["retained_summary"]["after_known"], size(1053, 6144, 2))
        self.assertEqual(result["tracked_summary"]["after_known"], size(1053, 6144, 2))
        self.assertEqual(result["retained_categories"]["swiftpm"]["after_known"], size(29, 4096, 1))
        self.assertEqual(result["retained_summary"]["after_unknown_count"], 0)
        text = reporter.render_markdown(result)
        self.assertIn("削除候補のみ", text)
        self.assertIn("1.00 KiB (1,024 B)", text)
        self.assertIn("29 B", text)

    def test_tracked_roots_exclude_nested_candidates_and_retained_paths(self):
        events = fixture()
        events[0]["plan"]["candidates"][0]["path"] = "/fixture/SourcePackages/Build"
        events[1]["path"] = "/fixture/SourcePackages/Build"
        events[0]["plan"]["retained"] = [
            {"path": "/fixture/SourcePackages", "reason": "mixed_content", "category": "swiftpm",
             "before": size(500, 1024, 5)},
            {"path": "/fixture/SourcePackages/Logs", "reason": "logs", "category": "swiftpm",
             "before": size(25, 128, 1)}]
        events[2]["retained_after"] = [
            {"path": "/fixture/SourcePackages", "after": size(400, 896, 3)},
            {"path": "/fixture/SourcePackages/Logs", "after": size(25, 128, 1)}]
        result = self.report(events)
        self.assertEqual(result["tracked_summary"]["path_count"], 1)
        self.assertEqual(result["tracked_summary"]["before_known"], size(500, 1024, 5))
        self.assertEqual(result["tracked_summary"]["after_known"], size(400, 896, 3))
        self.assertEqual(result["retained_categories"]["swiftpm"]["before_known"], size(500, 1024, 5))
        self.assertEqual(result["retained_summary"]["path_count"], 1)
        self.assertEqual(len(result["tracked_excluded"]), 2)
        self.assertEqual(result["tracked_roots"][0]["path"], "/fixture/SourcePackages")
        self.assertEqual(result["summary"]["before_known"], size())

    def test_retained_unknown_and_partial_after_measurements_are_not_zero(self):
        events = fixture()
        result = self.report(events)
        self.assertEqual(result["retained_summary"]["before_unknown_count"], 1)
        self.assertEqual(result["retained_summary"]["after_unknown_count"], 1)
        self.assertIsNone(result["tracked_summary"]["before_after_difference"])
        events[0]["plan"]["retained"].append(
            {"path": "/fixture/downloads", "reason": "not_verified", "category": "download",
             "before": size(10, 128, 1)})
        events[2]["retained_after"] = [{"path": "/fixture/downloads", "after": size(10, 128, 1)}]
        result = self.report(events)
        self.assertEqual(result["retained_summary"]["after_known"], size(10, 128, 1))
        self.assertEqual(result["retained_summary"]["after_unknown_count"], 1)
        result = self.report(events[:2])
        self.assertEqual(result["retained_summary"]["after_unknown_count"], 2)
        self.assertIsNone(result["retained_summary"]["before_after_difference"])

    def test_unknown_parent_size_is_not_replaced_by_known_child(self):
        events = fixture()
        events[0]["plan"]["retained"] = [{"path": "/fixture", "reason": "not_measured"}]
        result = self.report(events)
        self.assertEqual(result["tracked_summary"]["before_unknown_count"], 1)
        self.assertEqual(result["tracked_summary"]["after_unknown_count"], 1)
        self.assertIsNone(result["tracked_summary"]["before_after_difference"])
        self.assertEqual(result["tracked_summary"]["path_count"], 1)

    def test_retained_after_unknown_duplicate_and_invalid_measurements_are_partial(self):
        for observations in (
                [{"path": "/not_in_plan", "after": size()}],
                [{"path": "/fixture/toolchains", "after": size()},
                 {"path": "/fixture/toolchains", "after": size()}],
                [{"path": "/fixture/toolchains", "after": size(-1)}]):
            events = fixture()
            events[2]["retained_after"] = observations
            self.assertEqual(self.report(events)["status"], "partial")

    def test_blocked_preserves_reason_and_incomplete_log(self):
        events = fixture()
        events[2]["status"] = "blocked"
        result = self.report([events[0], events[2]])
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["entries"][0]["status"], "not_attempted")

    def test_markdown_escapes_paths_and_keeps_multiline_reason(self):
        result = self.report(fixture())
        result["entries"][0]["path"] = "a|<script>\nb"
        text = reporter.render_markdown(result)
        self.assertIn("a&#124;&lt;script&gt;<br>b", text)
        self.assertIn("APFS", text)

    def test_cli_writes_both_refuses_overwrite_and_never_changes_journal(self):
        # Place all generated fixture files in this worktree's ignored staging area.
        staging = Path(os.environ.get("MAINTENANCE_TEST_ROOT", str(Path.cwd() / ".work-tmp/clear-runner-cache-tests")))
        staging.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="report-test-", dir=str(staging)) as folder:
            root = Path(folder)
            journal = root / "fixture.jsonl"
            raw = encode(fixture())
            journal.write_bytes(raw)
            args = ["--journal", str(journal), "--output-prefix", str(root / "report")]
            self.assertEqual(reporter.main(args), 0)
            self.assertEqual(journal.read_bytes(), raw)
            self.assertTrue((root / "report.md").exists())
            self.assertEqual(json.loads((root / "report.json").read_text())["status"], "success")
            self.assertEqual(reporter.main(args), 2)
            self.assertEqual(reporter.main(args + ["--overwrite"]), 0)
            self.assertEqual(journal.read_bytes(), raw)

    def test_cli_preflights_both_outputs_and_aliases(self):
        staging = Path(os.environ.get("MAINTENANCE_TEST_ROOT", str(Path.cwd() / ".work-tmp/clear-runner-cache-tests")))
        staging.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="report-test-", dir=str(staging)) as folder:
            root = Path(folder)
            journal = root / "original.json"
            journal.write_bytes(encode(fixture()))
            (root / "report.md").write_text("keep")
            args = ["--journal", str(journal), "--output-prefix", str(root / "report")]
            self.assertEqual(reporter.main(args), 2)
            self.assertFalse((root / "report.json").exists())
            args = ["--journal", str(journal), "--output-prefix", str(root / "original"), "--overwrite"]
            self.assertEqual(reporter.main(args), 2)
            original = journal.read_bytes()
            (root / "alias.json").symlink_to(journal)
            args = ["--journal", str(journal), "--output-prefix", str(root / "alias"), "--overwrite"]
            self.assertEqual(reporter.main(args), 2)
            self.assertEqual(journal.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
