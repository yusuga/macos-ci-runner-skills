#!/usr/bin/env python3
"""Render an immutable maintenance JSONL journal as JSON and Markdown (Python 3.9+)."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys


SIZE_KEYS = ("logical_bytes", "allocated_bytes", "files")
ENTRY_STATES = {"deleted", "failed", "skipped", "absent", "would_delete"}


def is_size(value):
    return (isinstance(value, dict) and all(
        isinstance(value.get(key), int) and not isinstance(value[key], bool)
        and value[key] >= 0 for key in SIZE_KEYS))


def size_sum(values):
    return {key: sum(value[key] for value in values) for key in SIZE_KEYS}


def difference(before, after):
    if before is None or after is None:
        return None
    return {key: before[key] - after[key] for key in SIZE_KEYS[:2]}


def disk(value):
    if not isinstance(value, dict):
        return None
    if not all(isinstance(value.get(key), int) and not isinstance(value[key], bool)
               and value[key] >= 0 for key in ("free_bytes", "total_bytes")):
        return None
    if value["free_bytes"] > value["total_bytes"]:
        return None
    return {key: value[key] for key in ("free_bytes", "total_bytes")}


def build_report(raw):
    """Keep usable evidence on malformed/interrupted input; never infer success."""
    issues = []
    events = []
    lines = raw.splitlines()
    interrupted = False
    for number, line in enumerate(lines, 1):
        try:
            event = json.loads(line)
        except (ValueError, UnicodeError):
            issues.append({"line": number, "code": "invalid_json"})
            if number == len(lines):
                interrupted = True
            continue
        if not isinstance(event, dict):
            issues.append({"line": number, "code": "event_not_object"})
            continue
        events.append((number, event))

    begin = None
    finish = None
    runner_state = None
    runner_history = []
    entry_events = []
    for number, event in events:
        kind = event.get("event")
        if finish is not None and kind != "runner":
            issues.append({"line": number, "code": "event_after_finish"})
        if kind == "begin":
            if begin is not None or entry_events or finish is not None:
                issues.append({"line": number, "code": "duplicate_or_late_begin"})
            else:
                begin = event
                runner_state = event.get("runner_state")
                if isinstance(runner_state, dict):
                    runner_history.append(runner_state)
        elif kind in ("entry", "entry_started"):
            if begin is None:
                issues.append({"line": number, "code": "entry_before_begin"})
            entry_events.append((number, event))
        elif kind == "finish":
            if finish is not None:
                issues.append({"line": number, "code": "duplicate_finish"})
            else:
                finish = event
                if event.get("runner_state") is not None:
                    runner_state = event["runner_state"]
                    if isinstance(runner_state, dict):
                        runner_history.append(runner_state)
        elif kind == "runner":
            if not isinstance(event.get("state"), dict):
                issues.append({"line": number, "code": "invalid_runner_state"})
            else:
                runner_state = event["state"]
                runner_history.append(runner_state)
        else:
            issues.append({"line": number, "code": "unknown_event"})
    if begin is None:
        issues.append({"code": "missing_begin"})
    if finish is None:
        interrupted = True
        issues.append({"code": "missing_finish"})

    begin = begin or {}
    finish = finish or {}
    mode = begin.get("mode")
    if mode not in ("preview", "clean"):
        issues.append({"code": "invalid_mode"})
    plan = begin.get("plan")
    if not isinstance(plan, dict):
        plan = {}
        issues.append({"code": "invalid_plan"})
    if plan.get("version") != 1 or isinstance(plan.get("version"), bool):
        issues.append({"code": "invalid_plan_version"})
    target = plan.get("target")
    if not isinstance(target, dict):
        target = {}
        issues.append({"code": "invalid_target"})

    candidates = plan.get("candidates", [])
    if not isinstance(candidates, list):
        candidates = []
        issues.append({"code": "invalid_candidates"})
    paths = {}
    rows = []
    for candidate in candidates:
        if not isinstance(candidate, dict) or not isinstance(candidate.get("path"), str):
            issues.append({"code": "invalid_candidate"})
            continue
        path = candidate["path"]
        if path in paths:
            issues.append({"code": "duplicate_candidate", "path": path})
            continue
        before = candidate.get("before")
        if not is_size(before):
            before = None
            issues.append({"code": "invalid_candidate_size", "path": path})
        category = candidate.get("category")
        if not isinstance(category, str) or not category:
            category = "unknown"
            issues.append({"code": "invalid_category", "path": path})
        row = {"path": path, "category": category,
               "reason": candidate.get("reason"), "before": before,
               "after": None, "status": "not_attempted", "error": None,
               "entry_valid": False}
        paths[path] = row
        rows.append(row)

    seen = set()
    started = set()
    invalid_starts = set()
    for number, event in entry_events:
        path = event.get("path")
        if not isinstance(path, str) or path not in paths:
            issues.append({"line": number, "code": "unknown_entry_path"})
            continue
        if event["event"] == "entry_started":
            if path in started or path in seen:
                issues.append({"line": number, "code": "duplicate_or_late_entry_started", "path": path})
                invalid_starts.add(path)
                paths[path]["entry_valid"] = False
                continue
            started.add(path)
            row = paths[path]
            row["status"] = "interrupted"
            if mode != "clean" or not is_size(event.get("before")) or event["before"] != row["before"]:
                issues.append({"line": number, "code": "invalid_entry_started", "path": path})
                invalid_starts.add(path)
            continue
        if path in seen:
            issues.append({"line": number, "code": "duplicate_entry", "path": path})
            continue
        seen.add(path)
        row = paths[path]
        issue_count = len(issues)
        state = event.get("status")
        if not isinstance(state, str) or state not in ENTRY_STATES:
            issues.append({"line": number, "code": "unknown_entry_status", "path": path})
            row["status"] = "invalid"
        else:
            row["status"] = state
        before = event.get("before")
        if not is_size(before) or before != row["before"]:
            issues.append({"line": number, "code": "entry_before_mismatch", "path": path})
        after = event.get("after")
        if after is not None and not is_size(after):
            issues.append({"line": number, "code": "invalid_after_size", "path": path})
            after = None
        row["after"] = after
        row["error"] = event.get("error")
        if (mode == "preview" and state in ("deleted", "absent")) or (
                mode == "clean" and state == "would_delete"):
            issues.append({"line": number, "code": "mode_status_mismatch", "path": path})
        if state in ("deleted", "absent") and (after is None or any(after[key] for key in SIZE_KEYS)):
            issues.append({"line": number, "code": "nonzero_or_unknown_deleted_size", "path": path})
        if mode == "preview" and after is not None and after != row["before"]:
            issues.append({"line": number, "code": "preview_size_changed", "path": path})
        row["entry_valid"] = issue_count == len(issues) and path not in invalid_starts

    reported_status = finish.get("status")
    if finish and reported_status not in ("success", "partial", "blocked"):
        issues.append({"code": "invalid_finish_status"})
    protected_check = finish.get("protected_check")
    if not (isinstance(protected_check, dict)
            and isinstance(protected_check.get("unchanged"), bool)
            and isinstance(protected_check.get("changed"), list)):
        protected_check = None
        if finish:
            issues.append({"code": "missing_or_invalid_protected_check"})
    elif protected_check["unchanged"] != (not protected_check["changed"]):
        issues.append({"code": "inconsistent_protected_check"})
    elif not protected_check["unchanged"]:
        issues.append({"code": "protected_files_changed"})

    disk_before = disk(plan.get("disk_before"))
    disk_after = disk(finish.get("disk_after"))
    if plan and disk_before is None:
        issues.append({"code": "missing_or_invalid_disk_before"})
    if finish.get("disk_after") is not None and disk_after is None:
        issues.append({"code": "invalid_disk_after"})
    if disk_before and disk_after and disk_before["total_bytes"] != disk_after["total_bytes"]:
        issues.append({"code": "disk_total_changed"})
    if reported_status == "success" and any(row["status"] in ("not_attempted", "interrupted", "invalid", "failed", "skipped")
                                               for row in rows):
        issues.append({"code": "success_with_incomplete_entries"})
    runner_restore = runner_state.get("restore") if isinstance(runner_state, dict) else None
    if runner_restore in ("pending", "failed"):
        issues.append({"code": "runner_restore_" + runner_restore})
    elif mode == "clean" and runner_restore not in ("verified_online", "not_needed"):
        issues.append({"code": "runner_restore_unconfirmed"})
    runner_invariants = {}
    for state in runner_history:
        for key in ("before", "stopped_by_this_invocation"):
            if key not in state:
                continue
            if key in runner_invariants and state[key] != runner_invariants[key]:
                issues.append({"code": "runner_state_contradiction", "field": key})
            elif key not in runner_invariants:
                runner_invariants[key] = state[key]
        if ("before" in state and state["before"] not in ("online", "stopped")) or (
                "stopped_by_this_invocation" in state
                and not isinstance(state["stopped_by_this_invocation"], bool)):
            issues.append({"code": "invalid_runner_state_fields"})
    if mode == "clean" and runner_restore == "not_needed" and (
            runner_invariants.get("before") == "online"
            or runner_invariants.get("stopped_by_this_invocation") is True):
        issues.append({"code": "runner_not_needed_contradiction"})
    if mode == "clean" and runner_restore in ("verified_online", "not_needed"):
        expected_before = "online" if runner_restore == "verified_online" else "stopped"
        expected_stopped = runner_restore == "verified_online"
        if (runner_invariants.get("before") != expected_before
                or runner_invariants.get("stopped_by_this_invocation") is not expected_stopped):
            issues.append({"code": "runner_restore_state_mismatch"})
    scope_complete = plan.get("scope_complete")
    if not isinstance(scope_complete, bool):
        issues.append({"code": "missing_or_invalid_scope_complete"})
    elif mode == "clean" and not scope_complete:
        issues.append({"code": "scope_incomplete"})
    if reported_status == "blocked":
        status = "blocked"
    elif issues or reported_status != "success":
        status = "partial"
    else:
        status = "success"

    def totals(selected):
        known_before = [row["before"] for row in selected if row["before"] is not None]
        known_after = [row["after"] for row in selected if row["after"] is not None]
        deleted = [row["before"] for row in selected
                   if row["status"] == "deleted" and row["before"] is not None
                   and row["entry_valid"] and row["after"] is not None
                   and not any(row["after"][key] for key in SIZE_KEYS)
                   and mode == "clean"]
        before_total = size_sum(known_before)
        after_total = size_sum(known_after)
        delta = (difference(before_total, after_total)
                 if len(known_before) == len(selected) == len(known_after) else None)
        return {"candidate_count": len(selected), "before_known": before_total,
                "before_unknown_count": len(selected) - len(known_before),
                "after_known": after_total, "before_after_difference": delta,
                "after_unknown_count": len(selected) - len(known_after),
                "deleted_allocated_bytes": sum(value["allocated_bytes"] for value in deleted)}

    categories = {category: totals([row for row in rows if row["category"] == category])
                  for category in sorted(set(row["category"] for row in rows))}
    for row in rows:
        row["before_after_difference"] = difference(row["before"], row["after"])
    retained = plan.get("retained", [])
    protected = plan.get("protected", [])
    for key, value in (("retained", retained), ("protected", protected)):
        if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
            issues.append({"code": "invalid_" + key})
            if status == "success":
                status = "partial"
    retained = retained if isinstance(retained, list) else []
    protected = protected if isinstance(protected, list) else []
    retained_rows = []
    retained_paths = set()
    for item in retained:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            issues.append({"code": "invalid_retained_path"})
            continue
        path = item["path"]
        if path in retained_paths:
            issues.append({"code": "duplicate_retained_path", "path": path})
            continue
        retained_paths.add(path)
        before = item.get("before")
        if before is not None and not is_size(before):
            issues.append({"code": "invalid_retained_before", "path": path})
            before = None
        category = item.get("category")
        retained_rows.append({"path": path, "category": category if isinstance(category, str) else "unknown",
                              "reason": item.get("reason"), "before": before, "after": None,
                              "status": "retained", "entry_valid": False})
    retained_by_path = {row["path"]: row for row in retained_rows}
    retained_after = finish.get("retained_after", [])
    if not isinstance(retained_after, list):
        issues.append({"code": "invalid_retained_after"})
        retained_after = []
    seen_retained_after = set()
    for item in retained_after:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str) or item["path"] not in retained_by_path:
            issues.append({"code": "unknown_retained_after_path"})
            continue
        path = item["path"]
        if path in seen_retained_after:
            issues.append({"code": "duplicate_retained_after", "path": path})
            retained_by_path[path]["after"] = None
            continue
        seen_retained_after.add(path)
        after = item.get("after")
        if after is not None and not is_size(after):
            issues.append({"code": "invalid_retained_after_size", "path": path})
            after = None
        retained_by_path[path]["after"] = after
    for row in retained_rows:
        row["before_after_difference"] = difference(row["before"], row["after"])

    def top_roots(selected):
        roots = []
        excluded = []
        for row in sorted(selected, key=lambda item: (len(Path(item["path"]).parts), item["path"],
                                                     item.get("source") != "retained")):
            normalized = os.path.normpath(row["path"])
            parent = next((root for root in roots if normalized == os.path.normpath(root["path"])
                           or normalized.startswith(os.path.normpath(root["path"]).rstrip("/") + "/")), None)
            if parent is None:
                roots.append(row)
            else:
                excluded.append({"path": row["path"], "source": row.get("source"),
                                 "counted_under": parent["path"]})
        return roots, excluded

    def area_totals(selected):
        result = totals(selected)
        result["path_count"] = result.pop("candidate_count")
        result.pop("deleted_allocated_bytes")
        return result

    retained_roots, _ = top_roots(retained_rows)
    retained_categories = {category: area_totals(top_roots(
        [row for row in retained_rows if row["category"] == category])[0])
        for category in sorted(set(row["category"] for row in retained_rows))}
    tracked_roots, tracked_excluded = top_roots(
        [dict(row, source="candidate") for row in rows]
        + [dict(row, source="retained") for row in retained_rows])
    if issues and status == "success":
        status = "partial"
    return {"version": 1, "mode": mode, "status": status,
            "completion": "interrupted" if interrupted else "finished",
            "reported_status": reported_status, "target": target,
            "scope_complete": scope_complete,
            "summary_scope": "candidates_only",
            "created_at": plan.get("created_at"), "summary": totals(rows),
            "finished_at": finish.get("finished_at"),
            "categories": categories, "entries": rows, "retained": retained,
            "retained_entries": retained_rows, "retained_summary": area_totals(retained_roots),
            "retained_categories": retained_categories,
            "tracked_summary": area_totals(tracked_roots), "tracked_roots": tracked_roots,
            "tracked_excluded": tracked_excluded,
            "protected": protected, "protected_check": protected_check,
            "disk_before": disk_before, "disk_after": disk_after,
            "disk_free_delta_bytes": (disk_after["free_bytes"] - disk_before["free_bytes"]
                                      if disk_before and disk_after else None),
            "runner_state_before": begin.get("runner_state"),
            "runner_state_after": runner_state, "issues": issues,
            "journal_sha256": hashlib.sha256(raw).hexdigest()}


def cell(value):
    if value is None:
        return "未確認"
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value).replace("&", "&amp;").replace("<", "&lt;").replace(
        ">", "&gt;").replace("|", "&#124;").replace("\r", "&#13;").replace("\n", "<br>")


def size_text(value):
    if value is None:
        return "未確認"
    return "論理 {} / 割当 {} / {:,} files".format(
        byte_text(value["logical_bytes"]), byte_text(value["allocated_bytes"]), value["files"])


def byte_text(value):
    if value is None:
        return "未確認"
    units = ("B", "KiB", "MiB", "GiB", "TiB", "PiB", "EiB")
    scaled = float(value)
    index = 0
    while abs(scaled) >= 1024 and index < len(units) - 1:
        scaled /= 1024
        index += 1
    if index == 0:
        return "{:,} B".format(value)
    return "{:.2f} {} ({:,} B)".format(scaled, units[index], value)


def difference_text(value):
    if value is None:
        return "未確認"
    return "論理 {} / 割当 {}".format(byte_text(value["logical_bytes"]), byte_text(value["allocated_bytes"]))


def disk_text(value):
    if value is None:
        return "未確認"
    return "空き {} / 全体 {}".format(byte_text(value["free_bytes"]), byte_text(value["total_bytes"]))


def render_markdown(report):
    summary = report["summary"]
    lines = ["# CI runner キャッシュ削除比較レポート", "",
             "- モード: " + cell(report["mode"]),
             "- 判定: " + cell(report["status"]),
             "- cache 処理の申告結果: " + cell(report["reported_status"]),
             "- 対象範囲の確認完了: " + cell(report["scope_complete"]),
             "- 作成日時: " + cell(report["created_at"]),
             "- 終了日時: " + cell(report["finished_at"]),
             "- ログ完了: " + cell(report["completion"]),
             "- 対象: " + cell(report["target"]),
             "- 原本 SHA-256: " + report["journal_sha256"], ""]
    if report["mode"] == "preview":
        lines += ["preview は削除予定の確認です。実削除や runner の停止・復帰を示しません。", ""]
    lines += ["## 削除候補のみの容量", "",
              "以下の候補合計は保留対象を含みません。全追跡領域と保留対象の残量は後続の別表に示します。", "",
              "- 削除前候補の既知合計: " + size_text(summary["before_known"]),
              "- 削除前サイズ不明: {} 件".format(summary["before_unknown_count"]),
              "- 処理後の既知残量: " + size_text(summary["after_known"]),
              "- 処理後残量不明: {} 件".format(summary["after_unknown_count"]),
              "- 処理前 − 処理後: " + difference_text(summary["before_after_difference"]),
              "- deleted と記録された割当量: " + byte_text(summary["deleted_allocated_bytes"]),
              "- ディスク空き容量の変化: " + byte_text(report["disk_free_delta_bytes"]),
              "- ディスク処理前: " + disk_text(report["disk_before"]),
              "- ディスク処理後: " + disk_text(report["disk_after"]), "",
              "割当量と空き容量の変化は別の観測値です。APFS の共有ブロック・snapshot・圧縮、"
              "他プロセスの書き込み等により一致せず、空き容量の変化が 0 または負値でも削除失敗とは断定しません。",
              "処理後残量不明は 0 として扱いません。", "", "## 削除候補のみのカテゴリ別", "",
              "|カテゴリ|候補数|処理前既知|処理後既知|処理後不明|処理前 − 処理後|deleted 割当量|",
              "|---|---:|---|---|---:|---|---|"]
    for category, total in report["categories"].items():
        lines.append("|{}|{}|{}|{}|{}|{}|{}|".format(
            cell(category), total["candidate_count"], size_text(total["before_known"]),
            size_text(total["after_known"]), total["after_unknown_count"],
            difference_text(total["before_after_difference"]), byte_text(total["deleted_allocated_bytes"])))
    lines += ["", "## 削除候補のみのパス別", "", "|パス|カテゴリ|理由|状態|処理前|処理後|処理前 − 処理後|エラー分類|",
              "|---|---|---|---|---|---|---|---|"]
    for row in report["entries"]:
        lines.append("|{}|{}|{}|{}|{}|{}|{}|{}|".format(
            cell(row["path"]), cell(row["category"]), cell(row["reason"]), cell(row["status"]),
            size_text(row["before"]), size_text(row["after"]),
            difference_text(row["before_after_difference"]), cell(row["error"])))
    for title, key in (("保留対象の容量", "retained_summary"), ("全追跡領域の容量（削除候補 + 保留対象）", "tracked_summary")):
        total = report[key]
        lines += ["", "## " + title, "",
                  "- 最上位 root 数: {}".format(total["path_count"]),
                  "- 処理前既知合計: " + size_text(total["before_known"]),
                  "- 処理前サイズ不明: {} 件".format(total["before_unknown_count"]),
                  "- 処理後既知残量: " + size_text(total["after_known"]),
                  "- 処理後残量不明: {} 件".format(total["after_unknown_count"]),
                  "- 処理前 − 処理後: " + difference_text(total["before_after_difference"])]
    lines += ["", "全追跡領域はログにあるパスだけを対象とし、ディスク全体の cache 残量を示しません。"
              "包含される子パスは最上位 root の実測に含め、重複加算しません。"
              "root のサイズが不明なら子の既知サイズで置き換えず不明として扱います。", "",
              "## 全追跡領域の計上 root", "", "|パス|区分|処理前|処理後|",
              "|---|---|---|---|"]
    for row in report["tracked_roots"]:
        lines.append("|{}|{}|{}|{}|".format(cell(row["path"]), cell(row["source"]),
                                         size_text(row["before"]), size_text(row["after"])))
    if report["tracked_excluded"]:
        lines += ["", "包含により重複計上を除外したパス:", ""]
        lines.extend("- {} → {}".format(cell(item["path"]), cell(item["counted_under"]))
                     for item in report["tracked_excluded"])
    lines += ["", "## 保留対象のパス別残量と理由", "",
              "|パス|カテゴリ|保持理由|処理前|処理後|処理前 − 処理後|",
              "|---|---|---|---|---|---|"]
    for row in report["retained_entries"]:
        lines.append("|{}|{}|{}|{}|{}|{}|".format(cell(row["path"]), cell(row["category"]),
            cell(row["reason"]), size_text(row["before"]), size_text(row["after"]),
            difference_text(row["before_after_difference"])))
    lines += ["", "## 保留対象のカテゴリ別残量", "",
              "同じカテゴリ内の包含パスは最上位 root のみ計上します。カテゴリをまたぐ包含は全追跡領域の合計で除外します。", "",
              "|カテゴリ|root数|処理前既知|処理前不明|処理後既知|処理後不明|処理前 − 処理後|",
              "|---|---:|---|---:|---|---:|---|"]
    for category, total in report["retained_categories"].items():
        lines.append("|{}|{}|{}|{}|{}|{}|{}|".format(cell(category), total["path_count"],
            size_text(total["before_known"]), total["before_unknown_count"],
            size_text(total["after_known"]), total["after_unknown_count"],
            difference_text(total["before_after_difference"])))
    for title, key in (("保護対象", "protected"),):
        lines += ["", "## " + title, ""]
        lines.extend(["- " + cell(item) for item in report[key]] or ["記録なし"])
    lines += ["", "## 保護確認", "", cell(report["protected_check"]), "",
              "## Runner 状態", "", "- 処理前: " + cell(report["runner_state_before"]),
              "- 処理後: " + cell(report["runner_state_after"]), "",
              "状態はログに記録された値です。未提供の停止・復帰結果は未確認です。", "",
              "## ログの問題", ""]
    lines.extend(["- " + cell(issue) for issue in report["issues"]] or ["検出なし"])
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--journal", required=True, type=Path)
    parser.add_argument("--output-prefix", required=True, type=Path)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args(argv)
    json_path = Path(str(args.output_prefix) + ".json")
    md_path = Path(str(args.output_prefix) + ".md")
    paths = (json_path, md_path)
    try:
        for path in paths:
            if path.resolve() == args.journal.resolve() or (
                    path.exists() and os.path.samefile(path, args.journal)):
                raise ValueError("output must not alias journal")
            if path.is_symlink():
                raise ValueError("output symlinks are refused")
            if path.exists() and not args.overwrite:
                raise ValueError("output exists; use --overwrite explicitly")
        report = build_report(args.journal.read_bytes())
        payloads = (json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                    render_markdown(report))
        created = []
        try:
            for path, payload in zip(paths, payloads):
                with path.open("w" if args.overwrite else "x", encoding="utf-8") as stream:
                    created.append(path)
                    stream.write(payload)
        except OSError:
            if not args.overwrite:
                for path in created:
                    path.unlink()
            raise
    except (OSError, ValueError) as error:
        print("report error: " + str(error), file=sys.stderr)
        return 2
    print(json.dumps({"status": report["status"], "json": str(json_path), "markdown": str(md_path)},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
