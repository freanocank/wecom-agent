"""Synthetic Windows forwards exercised through the conversation export options."""

import base64
import contextlib
import hashlib
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from local_fixtures import PNG, add_message, database, media_payload, pb

from decrypt.local_io import connect_readonly
from decrypt.local_query import MessageStore, parse_window
from decrypt.media_selection import stage_media
from decrypt.transcript_export import export_chat
from decrypt.windows_forwards import MAX_FORWARD_DEPTH


def record(*children):
    return pb(*[(1, child) for child in children])


def nested(*children):
    return pb((5, 4), (107, record(*children)))


def image(data, size_field=4):
    identifier = hashlib.md5(data, usedforsecurity=False).hexdigest()
    payload = media_payload(identifier, "private-filename.png")
    if size_field:
        payload += pb((size_field, len(data)))
    return pb((5, 14), (103, payload))


def embedded(page):
    return [base64.b64decode(value, validate=True) for value in re.findall('src="data:image/png;base64,([^"]+)"', page)]


class WindowsForwardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db, _ = database(self.root, windows=True)
        self.cache = self.root / "Cache"
        self.images = self.cache / "Image" / "2026-12"
        self.images.mkdir(parents=True)
        self.first, self.last = PNG, PNG + b"last"
        (self.images / "first.png").write_bytes(self.first)
        (self.images / "last.dat").write_bytes(self.last)
        self.text = pb((5, 2), (8, "https://invalid.example/avatar"), (101, "转发的正文"))

    def export(self, *args, name="chat.html"):
        options = parse_window(["101", "--out", str(self.root / "out" / name), *args],
                               positional="conversation", export=True)
        with contextlib.closing(connect_readonly(self.db)) as conn:
            result = export_chat(MessageStore(conn, platform="windows"), self.db, "101", options.out,
                                 selection=options.selection, media_map=options.media_map,
                                 with_media=options.with_media, cache_root=self.cache)
        return result, Path(result["out"]).read_text(encoding="utf-8")

    def test_linked_and_inline_preserve_order_repetitions_and_counts(self):
        add_message(self.db, 10, 4, record(image(self.first), nested(self.text, image(self.last, 19)), image(self.first)))
        add_message(self.db, 11, 4, record(image(self.last)), conv=102)
        expected = [self.first, self.last, self.first]
        for flags in (("--media", "all", "--single-file"), ("--media", "images"), ("--with-media",)):
            with self.subTest(flags=flags):
                result, page = self.export(*flags)
                self.assertEqual(result["media"], {"resolved": 1})
                self.assertEqual(result["media_items"], {"resolved": 3})
                self.assertIn("3 张图片", page)
                self.assertIn("转发的正文", page)
                self.assertNotIn("private-", page)
                self.assertNotIn("invalid.example", page)
                if result["single_file"]:
                    self.assertIsNone(result["manifest"])
                    self.assertIsNone(result["assets_directory"])
                    self.assertEqual(embedded(page), expected)
                    self.assertEqual(list((self.root / "out").iterdir()), [Path(result["out"])])
                else:
                    entry, = json.loads(Path(result["manifest"]).read_text(encoding="utf-8"))["entries"]
                    self.assertEqual([item["child_path"] for item in entry["items"]], [[1], [2, 2], [3]])
                    self.assertEqual([(self.root / "out" / path).read_bytes() for path in entry["files"]], expected)

    def test_partial_is_visible_in_order_even_without_a_manifest(self):
        add_message(self.db, 10, 4, record(image(self.first), nested(image(PNG + b"missing"), image(self.last))))
        for args in (("--media", "all", "--single-file"), ("--with-media",)):
            with self.subTest(args=args):
                result, page = self.export(*args)
                self.assertEqual(result["media"], {"partial": 1})
                self.assertEqual(result["media_items"], {"resolved": 2, "not_found": 1})
                self.assertIn("2 张图片", page)
                self.assertIn("转发图片已导出 2/3 张", page)
                missing = page.index("子消息 2.1 · 未找到本地原件")
                self.assertLess(page.index("<img "), missing)
                self.assertLess(missing, page.rindex("<img "))

    def test_parent_filters_and_mapping_allowlist_never_open_the_cache(self):
        add_message(self.db, 10, 4, record(self.text, nested(image(self.first), image(self.last))))
        mapping = self.root / "map.json"
        mapping.write_text('{"99":"irrelevant.png"}', encoding="utf-8")
        with patch("decrypt.media_manifest.CacheIndex", side_effect=AssertionError("unexpected lookup")):
            for flags in (("--media", "videos"), ("--media", "none"), ("--media-map", str(mapping)),
                          ("--media", "all", "--media-id", "1"), ("--media", "images", "--media-sender", "12"),
                          ("--media", "all", "--media-end", "1990-01-01")):
                with self.subTest(flags=flags):
                    result, page = self.export(*flags, "--single-file")
                    self.assertIn("转发的正文", page)
                    self.assertNotIn("<img ", page)
                    self.assertNotIn("转发图片已导出", page)
                    status = "not_found" if "--media-map" in flags else "excluded"
                    self.assertEqual(result["media"], {status: 1})
                    self.assertEqual(result["media_items"], {status: 2})
            mapped = PNG + b"manual"
            (self.root / "override.png").write_bytes(mapped)
            mapping.write_text('{"10":"override.png"}', encoding="utf-8")
            result, page = self.export("--media", "all", "--media-map", str(mapping), "--single-file")
            self.assertEqual(embedded(page), [mapped])
            self.assertEqual(result["unmatched_mapping_count"], 0)

    def test_size_limit_is_per_child_and_applies_before_hashing(self):
        add_message(self.db, 10, 4, record(image(self.first), nested(image(self.last))))
        limit = str(len(self.first) / 1048576)
        from decrypt.media_manifest import _digest
        with patch("decrypt.media_manifest._digest", wraps=_digest) as digest:
            result, page = self.export("--media", "images", "--media-id", "10", "--media-sender", "11",
                                       "--media-max-mb", limit, "--single-file")
        self.assertEqual(embedded(page), [self.first])
        self.assertIn("子消息 2.1 · 超过大小上限", page)
        self.assertEqual(result["media_items"], {"resolved": 1, "excluded": 1})
        self.assertEqual([call.args[0].name for call in digest.call_args_list], ["first.png"])

    def test_missing_size_requires_both_resource_id_and_matching_bytes(self):
        add_message(self.db, 10, 4, record(image(self.first, None)))
        _, page = self.export("--media", "images", "--single-file")
        self.assertFalse(embedded(page))  # Flat cache must not be searched without a size.
        indexed = self.images / hashlib.md5(self.first, usedforsecurity=False).hexdigest() / "original.dat"
        indexed.parent.mkdir()
        indexed.write_bytes(self.last)
        _, page = self.export("--media", "images", "--single-file")
        self.assertFalse(embedded(page))
        indexed.write_bytes(self.first)
        _, page = self.export("--media", "images", "--single-file")
        self.assertEqual(embedded(page), [self.first])

    def test_replaced_file_is_rejected_during_staging(self):
        add_message(self.db, 10, 4, record(image(self.last)))

        def replace(source, *args, **kwargs):
            source.write_bytes(PNG + b"fake")
            return stage_media(source, *args, **kwargs)

        for flags in (("--with-media",), ("--media", "images", "--single-file")):
            (self.images / "last.dat").write_bytes(self.last)
            with self.subTest(flags=flags), patch("decrypt.media_manifest.stage_media", side_effect=replace):
                result, page = self.export(*flags)
                self.assertEqual(result["media"], {"unreadable": 1})
                self.assertIn("原件校验失败", page)
                self.assertNotIn("<img ", page)
                self.assertIsNone(result["assets_directory"])
                self.assertFalse(list((self.root / "out").glob("*.assets-*")))

    def test_unparsed_branches_are_reported_without_counting_phantom_images(self):
        deep = image(self.last)
        for _ in range(MAX_FORWARD_DEPTH):
            deep = nested(deep)
        add_message(self.db, 10, 4, record(image(self.first), deep, pb((5, 4), (107, b"\x80"))))
        result, page = self.export("--media", "all")
        self.assertEqual(result["media"], {"partial": 1})
        self.assertEqual(result["media_items"], {"resolved": 1})
        self.assertIn("1 张图片", page)
        self.assertIn("转发层数超过上限", page)
        self.assertIn("子消息 3 · 无法解析转发内容", page)
        entry, = json.loads(Path(result["manifest"]).read_text(encoding="utf-8"))["entries"]
        self.assertEqual(entry["issues"][0]["child_path"], [2] + [1] * (MAX_FORWARD_DEPTH - 1))

    def test_text_only_and_structured_exports_do_not_publish_image_metadata(self):
        add_message(self.db, 10, 4, record(self.text, nested(image(self.first), self.text)))
        for suffix in ("html", "md", "txt", "json", "csv"):
            with self.subTest(suffix=suffix):
                result, body = self.export(name="messages." + suffix)
                self.assertIn("转发的正文\n转发的正文" if suffix != "json" else "转发的正文\\n转发的正文", body)
                self.assertNotIn("private-", body)
                self.assertNotIn("invalid.example", body)
                self.assertIsNone(result["manifest"])
