import json
import os
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import server
from online import docs, wecom_cli


class DocumentSearchTests(unittest.TestCase):
    def test_search_keeps_literal_terms_and_filters_across_pages(self):
        result = {"docs": [{"docid": "d1"}], "has_more": True, "next_cursor": "opaque+/=="}
        runner = Mock(return_value=result)
        options = {
            "keywords": ['"新 版本"', "LQA"], "search_scope": "title", "doc_types": ["sheet", "smartpage"],
            "creator_userids": ["creator"], "visitor_userids": ["visitor"],
            "created_after": "2026-10-01 00:00:00", "created_before": "2026-12-01 00:00:00",
            "opened_after": "2026-12-01 00:00:00", "opened_before": "2026-12-03 00:00:00",
            "sort_by": "modify_time", "limit": 2,
        }
        with patch.object(wecom_cli, "version", return_value="1.3.5"), patch.object(wecom_cli, "run_json", runner):
            first = json.loads(server.wecom_doc_search(**options))
            self.assertEqual(first, result)
            runner.assert_called_with(["doc", "search"], options)
            server.wecom_doc_search(**options, cursor=first["next_cursor"])
            runner.assert_called_with(["doc", "search"], {**options, "cursor": result["next_cursor"]})

    def test_filtered_search_without_keywords(self):
        runner = Mock(return_value={"errcode": 0})
        response = docs.search_documents([], doc_types=["pdf"], cli_version="1.3.5", runner=runner)
        self.assertEqual(response, {"errcode": 0})
        runner.assert_called_once_with(["doc", "search"], {
            "keywords": [], "doc_types": ["pdf"], "search_scope": "title_content", "sort_by": "best_match", "limit": 10,
        })

    def test_bad_search_inputs_never_reach_cli(self):
        runner = Mock()
        for options in (
            {"keywords": []}, {"keywords": [], "doc_types": []}, {"keywords": "plain"}, {"keywords": [" "]},
            {"keywords": ["test"] * 21}, {"doc_types": ["bad"]}, {"creator_userids": ["id"] * 51},
            {"visitor_userids": [None]}, {"sort_by": "unknown"}, {"search_scope": "unknown"},
            {"limit": False}, {"limit": 0}, {"limit": 101}, {"created_after": "2026-02-29 00:00:00"},
            {"opened_before": "2026-01-01T10:10:10"}, {"opened_after": "2026-12-10 00:00:00+08:00"},
            {"created_after": "2026-02-10 01:00:00", "created_before": "2026-02-10 00:00:00"},
        ):
            with self.subTest(options=options), self.assertRaises(ValueError):
                docs.search_documents(**{"keywords": ["word"], **options}, cli_version="1.3.5", runner=runner)
        runner.assert_not_called()

    def test_legacy_cli_rejects_both_new_methods(self):
        runner = Mock()
        with self.assertRaises(wecom_cli.WecomCliCompatibilityError):
            docs.search_documents(["abc"], cli_version="0.1.9", runner=runner)
        with self.assertRaises(wecom_cli.WecomCliCompatibilityError):
            docs.read_smartpage(docid="id", cli_version="0.1.9", runner=runner)
        runner.assert_not_called()


class SmartpageReadTests(unittest.TestCase):
    def test_editable_and_published_links_preserve_outline(self):
        tree = {"pages": [{"page_id": "p1"}, {"page_id": "p2", "parent_id": "p1"}], "rev": 7}
        runner = Mock(return_value=tree)
        for url, expected in (
            ("https://doc.weixin.qq.com/smartpage/a1_abc?from=share", "a1_abc"),
            ("https://page.weixin.qq.com/smartpage/p/b1_xyz#section", "b1_xyz"),
        ):
            with patch.object(wecom_cli, "version", return_value="1.3.5"), patch.object(wecom_cli, "run_json", runner):
                self.assertEqual(json.loads(server.wecom_smartpage_read(url=url)), tree)
                runner.assert_called_with(["smartpage", "pages", "get"], {"docid": expected, "content_type": "markdown"})

    def test_inline_page_from_stdout(self):
        page = {"pages": [{"page_id": "p2", "content_file_inner": "章节内容"}], "rev": 8}
        runner = Mock(return_value=page)
        response = docs.read_smartpage(docid="id", page_id="p2", content_type="text", cli_version="1.3.5", runner=runner)
        self.assertEqual(response, page)
        args, payload = runner.call_args.args
        self.assertEqual(payload, {"docid": "id", "page_id": "p2", "content_type": "text"})
        self.assertEqual(args[:3], ["smartpage", "pages", "get"])
        self.assertFalse(Path(args[args.index("--output-dir") + 1]).parent.exists())

    def test_large_page_reads_back_utf8_and_cleans_files(self):
        content = "正文😀\r\n" * 9000
        roots = []

        def runner(args, payload):
            saved = Path(args[args.index("--output-dir") + 1]) / "smartpage_content.json"
            metadata = Path(args[args.index("--output") + 1])
            roots.append(saved.parent.parent)
            saved.write_bytes(content.encode("utf-8"))
            item = {"page_id": payload["page_id"], "file_path": str(saved) if absolute else saved.name}
            data = {"rev": 17, "pages": [item]}
            metadata.write_text(json.dumps({"data": data} if absolute else data), encoding="utf-8")
            return {}

        for absolute in (True, False):
            result = docs.read_smartpage(docid="id", page_id="p1", cli_version="1.3.5", runner=runner)
            data = result["data"] if absolute else result
            self.assertEqual(data, {"rev": 17, "pages": [{"page_id": "p1", "content_file_inner": content}]})
            self.assertFalse(roots[-1].exists())

    def test_unexpected_file_and_page_responses_are_rejected_and_cleaned(self):
        roots = []

        def runner(args, payload):
            files = Path(args[args.index("--output-dir") + 1])
            roots.append(files.parent)
            outside = files.parent / "outside"
            outside.write_text("not page content", encoding="utf-8")
            if case == "wrong page":
                return {"pages": [{"page_id": "other"}]}
            if case == "multiple":
                return {"pages": [{"page_id": "p1"}, {"page_id": "p2"}]}
            if case == "symlink":
                (files / case).symlink_to(outside)
            if case == "hardlink":
                (files / case).hardlink_to(outside)
            return {"pages": [{"page_id": payload["page_id"], "file_path": case}]}

        cases = ["wrong page", "multiple", "../outside", "missing"]
        if os.name == "posix":
            cases.extend(["symlink", "hardlink"])
        for case in cases:
            with self.subTest(case=case), self.assertRaises(ValueError):
                docs.read_smartpage(docid="id", page_id="p1", cli_version="1.3.5", runner=runner)
            self.assertFalse(roots[-1].exists())

    def test_invalid_page_targets_never_reach_cli(self):
        runner = Mock()
        for target in (
            {}, {"docid": " "}, {"docid": "id", "page_id": " "}, {"docid": "id", "content_type": "bad"},
            {"url": "https://example.org/smartpage/id"}, {"url": "https://doc.weixin.qq.com/doc/id"},
            {"docid": "id", "url": "https://doc.weixin.qq.com/smartpage/id"},
        ):
            with self.subTest(target=target), self.assertRaises(ValueError):
                docs.read_smartpage(**target, runner=runner, cli_version="1.3.5")
        runner.assert_not_called()
