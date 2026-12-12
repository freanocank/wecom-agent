"""Synthetic message, cache and file fixtures only."""

import base64
import contextlib
import json
import os
import re
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from local_fixtures import PNG, add_message, database, media_payload

from decrypt.local_io import connect_readonly
from decrypt.local_query import MessageStore, parse_window
from decrypt.transcript_export import export_chat

MP4 = b"\x00\x00\x00\x18ftypisom" + b"sample" * 50000
WEBM = b"\x1a\x45\xdf\xa3\x9f\x42\x82\x84webmfixture"


class SelectedMediaTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db, self.long = database(self.root)
        self.out = self.root / "out"
        self.cache = self.root / "Cache"
        self.mapping = self.root / "media.json"
        for lid, kind, folder, name, content in [
            (10, 14, "Images", "demo.dat", PNG), (11, 15, "Files", "clip.mp4", MP4),
            (12, 15, "Files", "report.docx", b"private-doc"), (13, 16, "Voices", "a.silk", b"private-voice"),
        ]:
            identifier = f"{lid:032x}"
            source = self.cache / folder / "2026-12" / identifier / name
            source.parent.mkdir(parents=True)
            source.write_bytes(content)
            add_message(self.db, lid, kind, media_payload(identifier, name))
        add_message(self.db, 14, 14, media_payload("a" * 32), conv=102)

    def export(self, *args, name="chat.html"):
        options = parse_window(["101", "--out", str(self.out / name), *args], positional="conversation", export=True)
        with contextlib.closing(connect_readonly(self.db)) as conn:
            return export_chat(MessageStore(conn, sender=lambda _sid: "小明"), self.db, "101", options.out,
                               selection=options.selection, cache_root=self.cache, media_map=options.media_map)

    def test_single_file_contains_exact_media_and_nothing_else(self):
        result = self.export("--single-file", "--media", "all")
        self.assertEqual(result["media"], {"resolved": 2})
        self.assertIsNone(result["manifest"])
        self.assertIsNone(result["assets_directory"])
        file = self.out / "chat.html"
        self.assertEqual(list(self.out.iterdir()), [file])
        page = file.read_text(encoding="utf-8")
        self.assertIn("<video controls playsinline", page)
        self.assertIn("&lt;script&gt;alert", page)
        self.assertIn("后续消息", page)
        self.assertNotIn("private-", page)
        self.assertNotIn("autoplay", page)
        self.assertNotIn(".assets-", page)
        self.assertNotIn(str(self.root), page)
        for mime, data in [("video/mp4", MP4), ("image/png", PNG)]:
            encoded = re.search('src="data:' + mime + ';base64,([^"]+)"', page).group(1)
            self.assertEqual(base64.b64decode(encoded, validate=True), data)

    def test_filters_select_payloads_only(self):
        today = datetime.now(timezone.utc).astimezone().date().isoformat()
        for args, images, videos in (
            (["--media", "images"], 1, 0), (["--media", "videos"], 0, 1), (["--media", "none"], 0, 0),
            (["--media", "all", "--media-sender", "11", "--media-id", "11"], 0, 1),
            (["--media", "all", "--media-start", today, "--media-end", today, "--media-sender", "小明"], 1, 1),
            (["--media", "all", "--media-max-mb", "0.01"], 1, 0),
            (["--media", "all", "--media-start", "2099-12-01"], 0, 0),
            (["--media", "all", "--media-sender", "别人"], 0, 0),
        ):
            with self.subTest(args=args):
                result = self.export(*args, "--single-file")
                text = Path(result["out"]).read_text(encoding="utf-8")
                self.assertEqual((text.count("<img "), text.count("<video ")), (images, videos))
                self.assertIn("后续消息", text)
                self.assertEqual(text.count("<article>"), result["messages"])

    def test_linked_attachments_have_neutral_names_and_status(self):
        result = self.export("--media", "all", "--media-id", "11")
        manifest = json.loads(Path(result["manifest"]).read_text(encoding="utf-8"))
        linked = next(e for e in manifest["entries"] if e["kind"] == "video")
        self.assertEqual(linked["reason"], "resource_id_match")
        self.assertNotIn("clip.mp4", linked["files"][0])
        self.assertEqual((self.out / linked["files"][0]).read_bytes(), MP4)
        self.assertIn(linked["files"][0], Path(result["out"]).read_text(encoding="utf-8"))
        self.assertEqual(result["media"], {"resolved": 1, "excluded": 1})

    def test_mapping_cannot_open_other_conversation_or_filtered_media(self):
        add_message(self.db, 15, 99, "录屏")
        (self.root / "local.bin").write_bytes(WEBM)
        self.mapping.write_text(json.dumps({"14": "unrelated", "15": "local.bin", "10": "unrelated"}))
        with patch("decrypt.media_manifest.CacheIndex", side_effect=AssertionError("mapped only")):
            result = self.export("--media-map", str(self.mapping), "--media-id", "15", "--single-file")
        text = Path(result["out"]).read_text(encoding="utf-8")
        self.assertIn("data:video/webm", text)
        self.assertNotIn("<img ", text)
        self.assertNotIn("local.bin", text)
        self.assertEqual(result["unmatched_mapping_count"], 1)

    def test_invalid_and_ambiguous_files_do_not_leak(self):
        (self.root / "local.mp4").write_bytes(b"<script>private-bytes</script>")
        self.mapping.write_text(json.dumps({"10": ["local.png", "other.png"], "11": "local.mp4"}))
        result = self.export("--media", "all", "--media-map", str(self.mapping))
        self.assertEqual(result["media"], {"ambiguous": 1, "unreadable": 1})
        self.assertIsNone(result["assets_directory"])
        text = Path(result["out"]).read_text(encoding="utf-8")
        self.assertNotIn("private-bytes", text)
        self.assertNotIn("<video ", text)

    def test_manifest_cannot_replace_mapping(self):
        self.out.mkdir()
        path = self.out / "chat.media.json"
        path.write_text('{"10":"sample.png"}')
        with self.assertRaises(ValueError):
            self.export("--media-map", str(path))
        self.assertEqual(path.read_text(), '{"10":"sample.png"}')

    def test_rejects_bad_dates_and_incompatible_modes_before_writing(self):
        for args in (["--media", "all", "--with-media"], ["--media-sender", "x"],
                     ["--media", "images", "--media-max-mb", "nan"],
                     ["--media", "all", "--media-start", "2026-02-30"],
                     ["--media", "all", "--media-start", "2026-02-02", "--media-end", "2026-01-01"]):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.export(*args)
        with self.assertRaises(ValueError):
            self.export("--single-file", name="invalid.json")
        self.assertFalse(self.out.exists())

    @unittest.skipIf(os.name == "nt", "no symlink privileges in Windows CI")
    def test_mapped_symlink_does_not_get_embedded(self):
        (self.root / "real.mp4").write_bytes(MP4)
        (self.root / "fake.mp4").symlink_to(self.root / "real.mp4")
        self.mapping.write_text('{"11":"fake.mp4"}')
        result = self.export("--media-map", str(self.mapping), "--single-file")
        self.assertNotIn("<video ", Path(result["out"]).read_text(encoding="utf-8"))

    def test_mcp_forwards_selection_as_literal_arguments(self):
        import server
        with patch.object(server, "_call", return_value="ok") as call:
            server.wecom_export_chat("101", "out.html", media="all", media_senders=["--with-media", "小明"],
                                     media_ids=["11"], single_file=True, media_max_mb=4)
            args = call.call_args.args[1]
        options = parse_window(args, positional="conversation", export=True)
        self.assertFalse(options.with_media)
        self.assertEqual(options.selection.senders, {"--with-media", "小明"})
        self.assertEqual(options.selection.ids, {"11"})
        self.assertEqual(options.selection.max_bytes, 4 * 1024 * 1024)
        self.assertTrue(options.selection.single_file)

    def test_interrupted_single_file_preserves_previous_document(self):
        self.out.mkdir()
        file = self.out / "chat.html"
        file.write_bytes(b"old")
        with patch("decrypt.transcript_export.media_markup", side_effect=OSError("interrupted")), self.assertRaises(OSError):
            self.export("--media", "all", "--single-file")
        self.assertEqual(file.read_bytes(), b"old")
        self.assertEqual(list(self.out.iterdir()), [file])
