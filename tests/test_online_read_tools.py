import asyncio
import json
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import server
from online import sheets, smartsheets, wecom_cli


class SheetReadTests(unittest.TestCase):
    def setUp(self):
        self.runner = Mock(return_value={"truncated": True, "actual_range": "B2:D3"})
        self.target = {"docid": "DOCID", "cli_version": "1.3.5", "runner": self.runner}

    def test_workbook_and_history_use_document_scope(self):
        sheets.get_workbook(**self.target)
        self.runner.assert_called_with(["sheet", "workbook", "get"], {"docid": "DOCID"})
        sheets.get_version(**self.target)
        self.runner.assert_called_with(["sheet", "version", "get"], {"docid": "DOCID"})
        sheets.list_versions(**self.target, limit=30, cursor="next")
        self.runner.assert_called_with(["sheet", "version", "list"], {"docid": "DOCID", "limit": 30, "cursor": "next"})
        with self.assertRaises(ValueError):
            sheets.list_versions(**self.target, limit=51)

    def test_bounded_cells_preserve_projection_and_truncation(self):
        result = sheets.get_cells("tab", "B2:D8", include=["formula", "style"], **self.target)
        self.assertEqual(result, self.runner.return_value)
        expected = {"docid": "DOCID", "sheet": "tab", "range": "B2:D8"}
        self.runner.assert_called_with(["sheet", "cells", "get"], dict(expected, include=["formula", "style"]))
        sheets.get_cells("tab", "B2:D8", csv=True, **self.target)
        self.runner.assert_called_with(["sheet", "cells", "get"], dict(expected, csv=True))
        sheets.get_range(sheet_id="tab", cell_range="B2:D8", mode="csv", **self.target)
        self.runner.assert_called_with(
            ["sheet", "ranges", "get"], {"docid": "DOCID", "sheet_id": "tab", "mode": "csv", "range": "B2:D8"},
        )

    def test_invalid_read_never_falls_back_to_full_sheet(self):
        for options in ({"include": ["formula"], "csv": True}, {"include": ["unsupported"]}):
            with self.assertRaises(ValueError):
                sheets.get_cells("tab", "B2", **options, **self.target)
        for mode in ("csv", "default", "unknown"):
            with self.assertRaises(ValueError):
                sheets.get_range(sheet_id="tab", cell_range=" ", mode=mode, **self.target)
        with self.assertRaises(wecom_cli.WecomCliCompatibilityError):
            sheets.get_workbook(docid="DOCID", runner=self.runner, cli_version="0.1.9")
        self.runner.assert_not_called()

    def test_view_and_filtered_record_pagination_via_mcp(self):
        spec = {"conjunction": "and", "conditions": [{"field_title": "状态", "field_type": "single_select",
                "operator": "is", "string_value": {"value": ["进行中"]}}]}
        options = {"view_id": "view", "field_titles": ["状态", "附件"], "sort": [{"field_title": "状态"}], "filter_spec": spec}
        with patch.object(wecom_cli, "version", return_value="1.2.0"), patch.object(wecom_cli, "run_json", self.runner):
            server.wecom_smartsheet_views("tab", docid="DOCID", limit=20, cursor="opaque")
            payload = {"docid": "DOCID", "sheet_id": "tab", "limit": 20, "cursor": "opaque"}
            self.runner.assert_called_with(["smartsheet", "views", "list"], payload)
            server.wecom_smartsheet_records("tab", docid="DOCID", limit=20, cursor="opaque", start=77, **options)
            self.runner.assert_called_with(["smartsheet", "records", "list"], {**payload, **options})

    def test_bad_projections_and_empty_filters_fail_closed(self):
        for options in (
            {"field_ids": [], "field_titles": ["id"]}, {"field_titles": []}, {"field_ids": [""]},
            {"filter_spec": {}}, {"filter_spec": {"conditions": []}}, {"sort": "value"},
            {"limit": 1001}, {"start": -1}, {"limit": 1000, "field_titles": ["f"] * 10},
        ):
            with self.subTest(options=options), self.assertRaises(ValueError):
                smartsheets.get_records(sheet_id="tab", **options, **self.target)
        self.runner.assert_not_called()

    def test_mcp_schema_exposes_native_array_filters_and_read_only_history(self):
        tools = {tool.name: tool for tool in asyncio.run(server.mcp.list_tools())}
        props = tools["wecom_smartsheet_records"].inputSchema["properties"]
        self.assertTrue({"field_ids", "field_titles", "view_id", "filter_spec", "sort"} <= props.keys())
        self.assertIn("wecom_smartsheet_download_attachment", tools)
        self.assertIn("wecom_sheet_get_cells", tools)
        self.assertNotIn("wecom_sheet_rollback", tools)


class DownloadTests(unittest.TestCase):
    def test_download_preserves_literal_url_and_checks_bytes(self):
        for file_url, data in [("*ss*opaque", b""), ("https://example.test/a?b=1&c=$(echo)'", b"ok")]:
            def run(args, payload, file_url=file_url, data=data):
                self.assertEqual(args[:3], ["smartsheet", "files", "download"])
                self.assertEqual(payload, {"url": file_url})
                files = Path(args[args.index("--output-dir") + 1])
                self.addCleanup(shutil.rmtree, files.parent, ignore_errors=True)
                saved = files / "演示.json"
                saved.write_bytes(data)
                metadata = Path(args[args.index("--output") + 1])
                metadata.write_text(json.dumps({"file_path": str(saved), "size": len(data)}), encoding="utf-8")
                return {}

            result = smartsheets.download_attachment(file_url, runner=run, cli_version="1.3.5")
            self.assertEqual(result["size"], len(data))
            self.assertEqual(Path(result["file_path"]).read_bytes(), data)
            self.assertNotIn(file_url, str(result))

    def test_no_filename_or_local_path_as_attachment(self):
        runner = Mock()
        for value in ("", "report.txt", "file:///tmp/path", "*ss*", "https://user@host/path", "*ss*bad\nurl"):
            with self.assertRaises(ValueError):
                smartsheets.download_attachment(value, runner=runner, cli_version="1.3.5")
        runner.assert_not_called()

    def test_cleanup_on_missing_wrong_size_outside_directory_and_timeout(self):
        for failure in ("missing", "size", "outside", "timeout", "error"):
            def run(args, payload, failure=failure):
                self.root = Path(args[args.index("--output-dir") + 1]).parent
                saved = self.root / "files" / "example"
                saved.write_bytes(b"123")
                if failure == "timeout":
                    raise subprocess.TimeoutExpired(["*ss*private"], 60)
                if failure == "error":
                    raise wecom_cli.WecomCliError(args, 1, "", "failure for *ss*private")
                if failure == "missing":
                    saved.unlink()
                if failure == "outside":
                    saved = saved.rename(self.root / "outside")
                return {"file_path": str(saved), "size": 4 if failure == "size" else 3}

            with self.subTest(failure=failure), self.assertRaises(ValueError) as ctx:
                smartsheets.download_attachment("*ss*private", runner=run, cli_version="1.2.0")
            self.assertNotIn("*ss*private", str(ctx.exception))
            self.assertFalse(self.root.exists())


if __name__ == "__main__":
    unittest.main()
