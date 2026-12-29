import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from local_fixtures import add_message, database, media_payload

import history
import history_core
from decrypt import export_wxwork
from decrypt.local_query import MessageStore


class HistoryIntegration(unittest.TestCase):
    def test_page_renders_only_returned_rows(self):
        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        conn.execute(
            "CREATE TABLE MESSAGE(LID INTEGER PRIMARY KEY, RID INTEGER, conv_id INTEGER, sender_id INTEGER, content_type INTEGER, send_time INTEGER, content BLOB)"
        )
        conn.executemany(
            "INSERT INTO MESSAGE VALUES(?,?,?,?,?,?,?)",
            ((i, i, 101, 11, 0, 1700000000 + i, "测试") for i in range(10000)),
        )
        store = MessageStore(conn, conversations={101: "项目"})
        with patch.object(export_wxwork, "render", wraps=export_wxwork.render) as fn:
            page = store.read_chat("101", limit=50, offset=25)
            self.assertEqual((page["count"], page["total"], fn.call_count), (50, 10000, 50))

    def test_native_profiles(self):
        for windows in [False, True]:
            with tempfile.TemporaryDirectory() as tmp:
                db, _ = database(tmp, windows=windows)
                ident = "a" * 32
                add_message(db, 9, 15, media_payload(ident, "report.xlsx"))
                dest = Path(tmp, "File" if windows else "Files", ident)
                dest.mkdir(parents=True)
                (dest / "report.xlsx").write_bytes(b"test")
                conn = sqlite3.connect(db)
                try:
                    store = MessageStore(
                        conn, platform="windows" if windows else "macos", conversations={"101": "项目"}
                    )
                    source = history.Source(store, "test", lambda: tmp)
                    result = history_core.run(
                        source, start="2020-01-01", conversations=["101"], action="files", extension="xlsx"
                    )
                    self.assertEqual(result["messages"][0]["cache"]["status"], "resolved")
                    self.assertEqual(len(result["messages"][0]["file_hash"]), 64)
                    self.assertIn("report.xlsx", json.dumps(result))
                    self.assertLessEqual(result["messages"][0]["timestamp"], time.time())
                finally:
                    conn.close()

    def test_reference_column(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, _ = database(tmp)
            conn = sqlite3.connect(db)
            try:
                conn.execute("ALTER TABLE MESSAGE ADD COLUMN reply_to_server_id INTEGER")
                conn.execute("UPDATE MESSAGE SET reply_to_server_id=1001 WHERE LID=2")
                source = history.Source(MessageStore(conn), "test", lambda: tmp)
                options = {"start": "2020-01-01", "conversations": ["101"]}
                reply = history_core.run(source, keyword="后续", **options)["messages"][0]
                context = history_core.run(source, action="context", message_id=reply["id"], **options)
                self.assertEqual(context["quoted_original"]["server_id"], "1001")
            finally:
                conn.close()
