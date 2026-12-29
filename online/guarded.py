"""Previewed sheet edits and meeting actions with explicit replay protection."""

import json
import math
import re
import sqlite3
import subprocess
from contextlib import closing
from datetime import datetime
from hashlib import sha256

from . import meeting_secretary as secretary
from .office import request
from .wecom_cli import require_confirmation


def fingerprint(data):
    return sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()


def column(text):
    value = 0
    for char in text:
        value = value * 26 + ord(char) - 64
    return value


def cells(target, height, width, runner):
    data = request("sheet cells get", dict(target, include=["formula"]), runner)
    matrix = data.get("cells")
    if (
        data.get("truncated")
        or data.get("not_viewable_cells")
        or data.get("actual_range") != target["range"]
        or not isinstance(matrix, list)
        or len(matrix) != height
        or any(not isinstance(row, list) or len(row) != width for row in matrix)
    ):
        raise ValueError("Incomplete, hidden or mismatched range. No verified snapshot.")

    def read(cell):
        if isinstance(cell, dict):
            if set(cell) - {"value", "style"}:
                raise ValueError("Protected formula, rich text, link or image in range.")
            return cell.get("value")
        return cell

    return [[read(c) for c in row] for row in matrix]


def edit(docid, sheet_id, cell_range, rows, preview_id="", confirmed=False, runner=None):
    match = re.fullmatch(r"([A-Z]{1,3})([1-9]\d*):([A-Z]{1,3})([1-9]\d*)", cell_range)
    if not docid.strip() or not sheet_id.strip() or not match:
        raise ValueError("Use docid, sheet ID and full A1 range such as B2:C3.")
    height = int(match[4]) - int(match[2]) + 1
    width = column(match[3]) - column(match[1]) + 1
    if (
        min(height, width) < 1
        or height * width > 500
        or not isinstance(rows, list)
        or len(rows) != height
        or any(not isinstance(r, list) or len(r) != width for r in rows)
    ):
        raise ValueError("Provide the exact rectangular matrix, 1..500 cells.")
    for row in rows:
        for value in row:
            if type(value) not in (str, int, float) or (isinstance(value, float) and not math.isfinite(value)):
                raise ValueError("Only literal strings and numbers are accepted.")
            if isinstance(value, str) and value.lstrip().startswith("="):
                raise ValueError("Formula input is disabled.")
    target = {"docid": docid, "sheet": sheet_id, "range": cell_range}

    def version():
        v = request("sheet version get", {"docid": docid}, runner).get("version")
        if type(v) not in (int, str) or v == "":
            raise ValueError("Missing workbook version.")
        return v

    before = version()
    old = cells(target, height, width, runner)
    key = fingerprint([target, before, old, rows])
    changes = [
        {"row": int(match[2]) + i, "column": column(match[1]) + j, "before": old[i][j], "after": v}
        for i, row in enumerate(rows)
        for j, v in enumerate(row)
        if old[i][j] != v or type(old[i][j]) is bool
    ]
    if version() != before or (preview_id and preview_id != key):
        raise ValueError("Preview is stale. Re-read and review changes.")
    if not confirmed:
        return dict(target, status="preview", version=before, preview_id=key, changes=changes)
    if not preview_id:
        raise ValueError("Preview the exact changes first.")
    if not changes:
        return {"status": "unchanged"}
    payload = dict(
        target, cells=json.dumps([[{"value": v} for v in r] for r in rows], ensure_ascii=False), verify=True
    )
    try:
        receipt = request("sheet cells batchset", payload, runner)
        actual = cells(target, height, width, runner)
        verified = (
            receipt.get("written_count") == height * width
            and receipt.get("affected_range") == cell_range
            and actual == rows
            and not any(type(c) is bool for r in actual for c in r)
        )
        return {"status": "verified" if verified else "unverified", "actual": actual, "version": version()}
    except (
        OSError,
        RuntimeError,
        ValueError,
        TypeError,
        AttributeError,
        sqlite3.Error,
        subprocess.SubprocessError,
    ):
        return {"status": "unverified", "notice": "Read the target range before any retry."}


def todos(project, report, owners, deadlines=None, preview_id="", confirmed=False, runner=None):
    """Bind tasks to a checked transcript. Reserve before sending, never auto-retry ambiguous outcomes."""
    deadlines = deadlines or {}
    with closing(secretary._open_state(project)) as db:
        row = secretary._load_run(db, project, report)
        secretary._format(report, row, project)
        actions = report["actions"]
        if not 1 <= len(actions) <= 20:
            raise ValueError("Provide 1..20 reviewed actions.")
        items, keys = [], []
        for index, action in enumerate(actions):
            owner = action.get("owner")
            userid = owners.get(owner)
            if not owner or not isinstance(userid, str) or not userid.strip():
                raise ValueError(f"Resolve the owner of action {index} to one official userid.")
            label = secretary._references(action["evidence"], json.loads(row["evidence"]), "evidence")
            item = {
                "title": action["task"],
                "follower_ids": [userid],
                "description": f"{row['subject']} · {label}",
            }
            due = deadlines.get(str(index), action.get("due"))
            if due:
                kind = "date" if len(due) == 10 else "datetime"
                datetime.strptime(due, "%Y-%m-%d" if kind == "date" else "%Y-%m-%d %H:%M:%S")
                item["deadline"] = {"type": kind, "value": due}
            elif action.get("due"):
                raise ValueError("Resolve all stated due dates.")
            items.append(item)
            keys.append(fingerprint([row["key"], action["task"].strip(), sorted(action["evidence"])]))
        if len(set(keys)) != len(keys):
            raise ValueError("Duplicate action.")
        key = fingerprint([row["key"], row["transcript_sha256"], items])
        db.execute("CREATE TABLE IF NOT EXISTS meeting_todos(action TEXT PRIMARY KEY, todo_id TEXT)")
        db.execute("BEGIN IMMEDIATE")
        known = [db.execute("SELECT todo_id FROM meeting_todos WHERE action=?", (k,)).fetchone() for k in keys]
        if any(known):
            return {
                "status": "already_attempted",
                "todo_ids": [x[0] if x else None for x in known],
                "notice": "Check unresolved actions before resubmitting.",
            }
        if not confirmed:
            return {"status": "preview", "preview_id": key, "items": items}
        require_confirmation(confirmed, "meeting todos")
        if preview_id != key:
            raise ValueError("Preview these exact todo items first.")
        secretary._load_run(db, project, report)
        db.executemany("INSERT INTO meeting_todos VALUES(?,NULL)", [(k,) for k in keys])
        db.commit()
        try:
            response = request("todo create", {"items": items}, runner)
            results = response.get("items", [])
            if len(results) != len(items):
                raise ValueError("Incomplete receipt")
            for k, result, item in zip(keys, results, items):
                if (
                    result.get("success") is True
                    and result.get("todo_id")
                    and result.get("title", item["title"]) == item["title"]
                ):
                    db.execute("UPDATE meeting_todos SET todo_id=? WHERE action=?", (result["todo_id"], k))
                elif result.get("success") is False:
                    db.execute("DELETE FROM meeting_todos WHERE action=?", (k,))
            db.commit()
            saved = [
                x[0]
                for k in keys
                if (x := db.execute("SELECT todo_id FROM meeting_todos WHERE action=?", (k,)).fetchone())
                and x[0]
            ]
            return {
                "status": "created" if len(saved) == len(items) else "partial_or_unverified",
                "todo_ids": saved,
                "items": results,
            }
        except (
            OSError,
            RuntimeError,
            ValueError,
            TypeError,
            AttributeError,
            sqlite3.Error,
            subprocess.SubprocessError,
        ):
            return {"status": "unverified", "notice": "Creation may have succeeded. Automatic replay blocked."}


def track(todo_ids, runner=None):
    if not 1 <= len(todo_ids) <= 20 or any(not t.strip() for t in todo_ids):
        raise ValueError("Supply 1..20 official todo IDs.")
    return request("todo get", {"items": [{"todo_id": tid} for tid in todo_ids]}, runner)
