import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import history_core as core


class Fixture:
    account = ("test", "sample")

    def __init__(self):
        self.coverage = {}
        self.data = [
            {
                "id": str(i),
                "timestamp": 1700000000 + i // 2,
                "content": "会议决定" + str(i),
                "type_code": "1",
                "kind": "text",
                "type": "文本",
                "sender": "同事",
                "sender_id": "A",
                "server_id": str(i),
            }
            for i in range(1, 7)
        ]

    def resolve(self, names):
        return names

    def rows(self, targets, since, until, action):
        for row in self.data:
            if since <= row["timestamp"] < until:
                yield row.copy()


class HistoryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        home = patch.object(Path, "home", return_value=Path(directory.name))
        home.start()
        self.addCleanup(home.stop)
        self.fixture = Fixture()

    def request(self, **options):
        return core.run(self.fixture, start="2023-11-13", end="2023-11-16", conversations=["test"], **options)

    def test_ties_and_scope(self):
        first = self.request(limit=2)
        self.fixture.data.append(dict(self.fixture.data[0], id="7", timestamp=1700000007))
        second = self.request(limit=5, cursor=first["next_cursor"])
        self.assertEqual([m["id"] for m in first["messages"] + second["messages"]], list("654321"))
        with self.assertRaises(ValueError):
            self.request(sender="A", cursor=first["next_cursor"])
        self.fixture.account = ["different"]
        with self.assertRaises(ValueError):
            self.request(cursor=first["next_cursor"])

    def test_checkpoint_late_change_retry_duplicate(self):
        self.fixture.data.append(self.fixture.data[0])
        first = self.request(action="sync", limit=2)
        second = self.request(action="sync", checkpoint=first["checkpoint"])
        self.assertEqual(second["count"], 4)
        self.assertEqual(first["coverage"]["duplicates"], 1)
        self.fixture.data[0]["content"] = "已完成"
        self.fixture.data.append(dict(self.fixture.data[1], id="7", timestamp=1699999999))
        for _ in range(2):
            delta = self.request(action="sync", checkpoint=second["checkpoint"])
            self.assertEqual([r["change"] for r in delta["messages"]], ["new", "updated"])
        self.assertEqual(self.request(action="sync", checkpoint=delta["checkpoint"])["count"], 0)
        with self.assertRaises(ValueError):
            self.request(action="sync", checkpoint=delta["checkpoint"], kind="voice")

    def test_context_and_evidence(self):
        self.fixture.data[3]["quoted_server_id"] = "1"
        result = self.request(action="context", message_id="4", radius=1)
        self.assertEqual(result["quoted_original"]["id"], "1")
        self.assertEqual([r["id"] for r in result["messages"]], list("345"))
        extra = [{"id": "e1", "content": "未完成", "timestamp": 1700000004, "source": "todo"}]
        project = self.request(action="project", extra=extra)
        self.assertEqual(project["messages"][0]["signal"], "blocked")
        self.assertEqual(project["messages"][1]["signal"], "decision")

    def test_media_cache_and_retry(self):
        self.fixture.data[0]["kind"] = "voice"
        with patch.object(
            self.fixture,
            "media",
            create=True,
            side_effect=[{"media_status": "not_found"}, {"media_status": "ok", "transcript": "文本"}],
        ) as fn:
            for retry in [False, False, True, True]:
                self.request(action="media", limit=10, retry=retry)
            self.assertEqual(fn.call_count, 2)
        self.assertEqual(self.request(cached=True, keyword="文本")["count"], 1)
        self.assertEqual(self.request(keyword="文本")["count"], 0)

    def test_file_versions(self):
        for i, row in enumerate(self.fixture.data[:3]):
            row.update(filename="test.XLSX", file_hash=str(i // 2))
        row = self.request(action="files", extension="xlsx")["messages"][0]
        self.assertEqual((row["same_name"], row["distinct_known_versions"]), (3, 2))

    def test_index_and_vector_reuse(self):
        if sqlite3.sqlite_version_info < (3, 34):
            self.skipTest("FTS5 trigram unavailable")
        self.assertEqual(self.request(action="index", keyword="会议决定1")["count"], 1)
        with patch(
            "history_native.vectors",
            side_effect=lambda texts: [[1, 0] if s.endswith("1") else [0, 1] for s in texts],
        ) as fn:
            self.assertEqual(self.request(action="semantic", keyword="结论1")["messages"][0]["id"], "1")
            self.request(action="semantic", keyword="讨论1")
            self.assertEqual(len(fn.call_args.args[0]), 1)
