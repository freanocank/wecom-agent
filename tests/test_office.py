import json
import shutil
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

from online import guarded, meeting_secretary, office


class OfficeTests(unittest.TestCase):
    def test_disk_download_revision_and_size(self):
        meta = {"id": "f", "file_size": 5, "update_time": "v1"}

        def run(args, payload):
            if args[:3] == ["disk", "files", "get"]:
                return {"file": meta.copy()}
            directory = Path(args[args.index("--output-dir") + 1])
            (directory / "x").write_bytes(b"hello")
            return {"file_path": "x", "size": 5}

        with self.assertRaises(ValueError):
            office.disk("download", file_id="f", expected_update_time="old", runner=run)
        result = office.disk("download", file_id="f", expected_update_time="v1", runner=run)
        path = Path(result["file_path"])
        self.addCleanup(shutil.rmtree, path.parent.parent)
        self.assertEqual(path.read_bytes(), b"hello")

        def mutate(args, payload):
            result = run(args, payload)
            if args[2] == "download":
                meta["update_time"] = "v2"
            return result

        with self.assertRaisesRegex(ValueError, "changed"):
            office.disk("download", file_id="f", expected_update_time="v1", runner=mutate)

    def test_disk_and_slide_writes_need_permission(self):
        for method, action in [
            (office.disk, "upload"),
            (office.slides, "create"),
            (office.slides, "insert"),
            (office.slides, "import"),
        ]:
            runner = Mock()
            with self.assertRaises(PermissionError):
                method(action, runner=runner)
            runner.assert_not_called()

    def test_mail_reads(self):
        run = Mock(return_value={"mail_list": [{"content": "文本"}]})
        office.mail("search", keywords=["工作"], limit=1, runner=run)
        run.assert_called_with(["mail", "search"], {"keywords": ["工作"], "limit": 1})
        result = office.mail("get", mail_ids=["m"], runner=run)
        self.assertEqual(result["mail_list"][0]["content"], "文本")
        with self.assertRaises(ValueError):
            office.mail("send", runner=run)

    def test_slide_verification(self):
        run = Mock(side_effect=[{"slide_count": 2}, {"slide_id": "a"}, {"page_id": "a"}])
        self.assertEqual(
            office.slides("insert", docid="demo", jsx="sample", confirmed=True, runner=run)["status"],
            "verified",
        )
        self.assertEqual(run.call_args_list[1].args[0], ["slide", "pages", "addjsx"])

    def test_sheet_guard(self):
        version, grid = {"version": 1}, {"actual_range": "A1:B1", "cells": [[1, {}]]}
        writes = []

        def run(args, payload):
            if "version" in args:
                return version
            if args[-1] == "batchset":
                writes.append(payload)
                grid["cells"] = json.loads(payload["cells"])
                return {"affected_range": "A1:B1", "written_count": 2}
            return grid

        params = {
            "docid": "docid",
            "sheet_id": "tab",
            "cell_range": "A1:B1",
            "rows": [[2, "test"]],
            "runner": run,
        }
        preview = guarded.edit(**params)
        self.assertEqual(len(preview["changes"]), 2)
        params.update(preview_id=preview["preview_id"], confirmed=True)
        version["version"] = 2
        with self.assertRaises(ValueError):
            guarded.edit(**params)
        version["version"] = 1
        for value in [{"formula": "=NOW()"}, {"link": "https://example.org"}]:
            grid["cells"] = [[1, value]]
            with self.assertRaises(ValueError):
                guarded.edit(**params)
        self.assertFalse(writes)
        grid["cells"] = [[1, {}]]
        self.assertEqual(guarded.edit(**params)["status"], "verified")
        self.assertTrue(writes[0]["verify"])

    def project(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "test.json"
        path.write_text(json.dumps({"subjects": ["例会"], "group": "测试"}))
        project = meeting_secretary.Project.load(path)
        with closing(meeting_secretary._open_state(project)) as db, db:
            db.execute(
                "INSERT INTO meeting_runs VALUES(?,?,?,?,?,?,?,?)",
                ("m", "m", "", "例会", "date", "ready", "test", '["line1"]'),
            )
        report = {
            "meeting_key": "m",
            "transcript_sha256": "test",
            "open_issues": [],
            "actions": [{"owner": "A", "task": "检查", "evidence": [1], "due": "周五"}],
        }
        return {"project": project, "report": report, "owners": {"A": "user"}, "deadlines": {"0": "2026-12-31"}}

    def test_todo_creation_and_dedup(self):
        args = self.project()
        run = Mock(return_value={"items": [{"todo_id": "t", "success": True}]})
        preview = guarded.todos(**args, runner=run)
        run.assert_not_called()
        self.assertEqual(preview["items"][0]["follower_ids"], ["user"])
        args.update(preview_id=preview["preview_id"], confirmed=True, runner=run)
        self.assertEqual(guarded.todos(**args)["todo_ids"], ["t"])
        self.assertEqual(guarded.todos(**args)["status"], "already_attempted")
        self.assertEqual(run.call_count, 1)
        guarded.track(["t"], runner=run)
        run.assert_called_with(["todo", "get"], {"items": [{"todo_id": "t"}]})

    def test_uncertain_todo_receipt_blocks_replay(self):
        args = self.project()
        preview = guarded.todos(**args)
        args.update(preview_id=preview["preview_id"], confirmed=True, runner=Mock(side_effect=TimeoutError()))
        self.assertEqual(guarded.todos(**args)["status"], "unverified")
        self.assertEqual(guarded.todos(**args)["status"], "already_attempted")
        self.assertEqual(args["runner"].call_count, 1)

    def test_project_review_keeps_local_evidence_out_of_network_requests(self):
        from datetime import datetime

        from online.project_review import review

        local = Mock(return_value={"messages": [{"content": "local-only"}]})
        runner = Mock(
            side_effect=[
                {
                    "items": [
                        {"status": "finished", "todo_id": "1"},
                        {
                            "status": "proceed",
                            "todo_id": "2",
                            "deadline": {"type": "date", "value": "2026-12-25"},
                        },
                    ]
                },
                {"mail_list": [{"subject": "mail"}]},
                {"content": "doc"},
            ]
        )
        data = review(
            "2026-12-24",
            "2026-12-28",
            ["private chat"],
            keyword="local-only",
            docids=["doc1"],
            mail_ids=["m"],
            todo_ids=["1", "2"],
            meeting_reports=[{"meeting_key": "meeting", "actions": ["local-only"]}],
            runner=runner,
            local=local,
            now=datetime.fromisoformat("2026-12-28T18:00:00+08:00"),
        )
        self.assertEqual([r["tracking"] for r in data["todos"]], ["completed", "overdue"])
        self.assertEqual(data["documents"][0]["document"]["content"], "doc")
        self.assertNotIn("local-only", str(runner.call_args_list))
        self.assertNotIn("private chat", str(runner.call_args_list))
