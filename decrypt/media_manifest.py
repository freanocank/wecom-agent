"""Resolve native WeCom resource IDs to local cache files without filename guesses.

Observed macOS profiles: 14=image, 15=file, 16=voice (field 10 resource ID,
file name in field 2); 29=emotion (field 6). Windows also stores images
inside forwarded messages and uses singular cache directory names.
"""

import hashlib
import os
import re
import shutil
import uuid
from collections import defaultdict
from pathlib import Path

try:
    from .local_io import atomic_output
    from .media_selection import stage_media
    from .protobuf_fields import fields, single_text
except ImportError:
    from local_io import atomic_output
    from media_selection import stage_media
    from protobuf_fields import fields, single_text

MEDIA_TYPES = {4: "image", 14: "image", 15: "file", 16: "voice", 29: "image"}
DIRECTORIES = {14: ("Images", "Image"), 4: ("Images", "Image"), 15: ("Files", "File"),
               16: ("Voices", "Voice"), 29: ("Emotions", "Emotion")}
HEX_ID = re.compile(r"[0-9a-fA-F]{32}\Z")
MAX_FORWARD_DEPTH = 8


def contained(path, root):
    return Path(path).resolve().is_relative_to(Path(root).resolve())


def image_suffix(header):
    for magic, suffix in ((b"\xff\xd8\xff", ".jpg"), (b"\x89PNG\r\n\x1a\n", ".png"),
                          (b"GIF87a", ".gif"), (b"GIF89a", ".gif")):
        if header.startswith(magic):
            return suffix
    if header.startswith(b"RIFF") and header[8:12] == b"WEBP":
        return ".webp"
    return ""


def resource(row):
    ct = int(row["type_code"])
    try:
        payload = fields(row["_raw"])
    except ValueError:
        return None
    identifier = single_text(payload, 6 if ct == 29 else 10)
    name = single_text(payload, 2) if ct != 29 else ""
    if not HEX_ID.fullmatch(identifier):
        return None
    if name and (name in (".", "..") or any(c in name for c in ("/", "\\", "\x00"))):
        return None
    return identifier.lower(), name


def _windows_forwarded_images(raw, prefix=()):
    """Return image payloads in forwarding order, or None for an unrecognized envelope."""
    if len(prefix) >= MAX_FORWARD_DEPTH:
        return None
    try:
        children = fields(raw).get(1, ())
    except ValueError:
        return None
    recognized, images = False, []
    for position, raw_child in enumerate(children, 1):
        try:
            child = fields(raw_child)
        except ValueError:
            continue
        kinds = child.get(5, [])
        if len(kinds) != 1 or not isinstance(kinds[0], int):
            continue
        child_path = (*prefix, position)
        if kinds == [4]:
            envelopes = child.get(107, ())
            nested = _windows_forwarded_images(envelopes[0], child_path) if len(envelopes) == 1 else None
            if nested is not None:
                recognized = True
                images.extend(nested)
            continue
        recognized = True
        if kinds == [14]:
            payloads = child.get(103, ())
            images.append((child_path, payloads[0] if len(payloads) == 1 else None))
    return images if recognized else None


def _fingerprint(path):
    return _stat_signature(path.stat())


def _stat_signature(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _stream_digest(stream, algorithm):
    digest = hashlib.new(algorithm, usedforsecurity=algorithm != "md5")
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(chunk)
    return digest.digest()


def _digest(path, algorithm="sha256"):
    before = _fingerprint(path)
    with path.open("rb") as stream:
        digest = _stream_digest(stream, algorithm)
    if before != _fingerprint(path):
        raise OSError("cache file changed during read")
    return digest


class CacheIndex:
    def __init__(self, root, *, exclude=None, index_windows_images=False):
        self.root = Path(root).expanduser().resolve()
        self.by_id = defaultdict(list)
        self.windows_images_by_size = defaultdict(list)
        if not self.root.is_dir():
            return
        for parent, directories, files in os.walk(self.root, followlinks=False):
            directories[:] = [d for d in directories if not (Path(parent) / d).is_symlink()
                              and (exclude is None or not contained(Path(parent) / d, exclude))]
            for name in files:
                path = Path(parent) / name
                if path.is_symlink() or not path.is_file() or name == ".DS_Store":
                    continue
                if not contained(path, self.root) or (exclude is not None and contained(path, exclude)):
                    continue
                relative = path.relative_to(self.root)
                if len(relative.parts) < 2:
                    continue
                if index_windows_images and relative.parts[0].casefold() == "image":
                    try:
                        self.windows_images_by_size[path.stat().st_size].append(path)
                    except OSError:
                        pass
                identifiers = {p[:32].lower() for p in relative.parts[1:]
                               if HEX_ID.fullmatch(p[:32]) and (len(p) == 32 or p[32] in "_.")}
                for identifier in identifiers:
                    self.by_id[(relative.parts[0], identifier)].append(path)

    def resolve(self, row, *, windows_forwarded_image=False):
        reference = resource(row)
        if reference is None:
            return "unsupported", "unsupported_message_profile", None
        identifier, name = reference
        paths = [p for sub in DIRECTORIES[int(row["type_code"])]
                 for p in self.by_id.get((sub, identifier), [])]
        if name:
            named = [p for p in paths if p.name == name]
            if named or int(row["type_code"]) == 15:
                paths = named
        # Prefer the original resource directory to _thumb / _hd variants.
        originals = [p for p in paths if identifier in [c.lower() for c in p.relative_to(self.root).parts[1:]]
                     or p.stem.lower() == identifier]
        paths = originals or paths
        if windows_forwarded_image:
            payload = fields(row["_raw"])
            sizes = {size for number in (4, 19) for size in payload.get(number, ())
                     if isinstance(size, int) and size > 0}
            if sizes:
                return self._resolve_windows_original(identifier, sizes, originals)
            paths = originals
        if not paths:
            return "not_found", "resource_not_cached", None
        try:
            if len(paths) > 1 and len({_digest(p) for p in paths}) > 1:
                return "ambiguous", "multiple_distinct_cached_files", None
        except OSError:
            return "not_found", "cache_changed_or_unreadable", None
        return "resolved", "resource_id_match", min(paths)


    def _resolve_windows_original(self, identifier, sizes, indexed):
        # Windows field 10 is the original's content MD5 in this observed forwarded-image profile.
        expected_md5 = bytes.fromhex(identifier)
        indexed = set(indexed)
        flat = (path for size in sizes for path in self.windows_images_by_size.get(size, ()) if path not in indexed)
        unreadable_candidate = False
        for candidates in (indexed, flat):
            matches = []
            for path in candidates:
                try:
                    if path.is_symlink() or not contained(path, self.root) or path.stat().st_size not in sizes:
                        continue
                    if _digest(path, "md5") == expected_md5:
                        matches.append(path)
                except OSError:
                    unreadable_candidate = True
            if matches:
                try:
                    if len(matches) > 1 and len({_digest(path) for path in matches}) > 1:
                        return "ambiguous", "multiple_distinct_cached_files", None
                except OSError:
                    return "not_found", "cache_changed_or_unreadable", None
                return "resolved", "windows_original_size_md5", min(matches)
        reason = "cache_changed_or_unreadable" if unreadable_candidate else "resource_not_cached"
        return "not_found", reason, None


def copy_cached(source, cache_root, destination_root, *, image=False, expected_md5=None):
    source, cache_root, destination_root = Path(source), Path(cache_root), Path(destination_root)
    if not contained(source, cache_root) or source.is_symlink():
        raise ValueError("unsafe_source_path")
    relative = source.relative_to(cache_root)
    before = _fingerprint(source)
    with source.open("rb") as stream:
        # Compare stat with stat and fstat with fstat. Windows exposes different
        # timestamp precision through the two APIs for the same unchanged file.
        opened = _stat_signature(os.fstat(stream.fileno()))
        header = stream.read(16)
        suffix = image_suffix(header) if image else ""
        if image and not suffix:
            return None
        if expected_md5 is not None:
            # A flat-cache candidate can be replaced between lookup and copy.
            stream.seek(0)
            if _stream_digest(stream, "md5") != expected_md5:
                raise OSError("cache file no longer matches the message")
        if suffix and relative.suffix.lower() not in (suffix, ".jpeg" if suffix == ".jpg" else suffix):
            relative = relative.with_name(relative.name + suffix)
        destination = destination_root / relative
        if not contained(destination, destination_root) or not contained(destination_root, destination_root.parent):
            raise ValueError("unsafe_output_path")
        if destination.exists():
            if destination.is_symlink() or _digest(destination) != _digest(source) or before != _fingerprint(source):
                raise OSError("resource changed within this export")
            return relative
        with atomic_output(destination, binary=True) as output:
            stream.seek(0)
            shutil.copyfileobj(stream, output)
            after = os.fstat(stream.fileno())
            if opened != _stat_signature(after):
                raise OSError("cache file changed during copy")
            if before != _fingerprint(source):
                raise OSError("cache file replaced during copy")
    return relative


def _export_attachment(row, index, directory, kind, *, windows_forwarded_image=False):
    if index is None:
        return {"status": "not_found", "reason": "cache_root_unavailable", "files": []}
    status, reason, source = index.resolve(row, windows_forwarded_image=windows_forwarded_image)
    files = []
    if source is not None:
        checksum = bytes.fromhex(resource(row)[0]) if reason == "windows_original_size_md5" else None
        try:
            relative = copy_cached(source, index.root, directory, image=kind == "image", expected_md5=checksum)
            if relative is None:
                status, reason = "encrypted_unsupported", "unrecognized_or_encrypted_image"
            else:
                files = [(Path(directory.name) / relative).as_posix()]
        except (ValueError, OSError):
            status, reason = "not_found", "cache_changed_unreadable_or_unsafe"
    return {"status": status, "reason": reason, "files": files}


def _export_forwarded_images(images, index, directory):
    items = []
    for child_path, payload in images:
        row = {"type_code": 14, "_raw": payload}
        attachment = _export_attachment(row, index, directory, "image", windows_forwarded_image=True)
        items.append({"child_path": list(child_path), **attachment})
    files = [file for item in items for file in item["files"]]
    if files:
        status = "resolved"
        reason = "embedded_images_resolved" if len(files) == len(items) else "embedded_images_partially_resolved"
    else:
        status, reason = items[0]["status"], items[0]["reason"]
    return {"status": status, "reason": reason, "files": files, "items": items}


def _manifest(database):
    snapshot = hashlib.sha256()
    database = Path(database).resolve()
    for path in (database, Path(str(database) + "-wal")):
        snapshot.update(str(path).encode("utf-8", "surrogateescape"))
        try:
            snapshot.update(repr(_fingerprint(path)).encode())
        except FileNotFoundError:
            pass
    snapshot_id = snapshot.hexdigest()
    return {"version": 1, "source": "wecom-local-cache", "snapshot": snapshot_id,
            "database": database.name, "assets_directory": None, "entries": []}


def _entry(manifest, row, kind):
    return {"message": {"snapshot": manifest["snapshot"], "database": manifest["database"], "table": row["table"],
                        "conversation_id": row["conv_id"], "local_id": row["local_id"],
                        "server_id": row["server_id"]},
            "kind": kind, "files": []}


def export_selected(rows, database, cache_root, directory, selection, mapping):
    """Match local IDs within one conversation. Explicit file mappings take priority."""
    manifest = _manifest(database)
    manifest["source"] = "wecom-local-media"
    matched = set()
    index = None
    for row in rows:
        lid = str(row["local_id"])
        paths = mapping.get(lid, ())
        if paths:
            matched.add(lid)
        kind = MEDIA_TYPES.get(row["type_code"])
        if paths and row["type_code"] == 4:
            kind = None  # A composite message may contain a video.
        if kind == "file" and not paths:
            reference = resource(row)
            if not reference or Path(reference[1]).suffix.lower() not in (".mp4", ".m4v", ".webm"):
                continue
            kind = "video"
        elif kind != "image":
            if not paths:
                continue
            kind = None  # A user-supplied file is identified by its signature.
        entry = _entry(manifest, row, kind or "media")
        manifest["entries"].append(entry)
        if ((kind and not selection.allows(kind))
                or not selection.matches(row["sender"], row["sender_id"], row["time"], lid)):
            entry.update(status="excluded", reason="selection")
            continue
        if len(paths) > 1:
            entry.update(status="ambiguous", reason="multiple_mapped_candidates")
            continue
        if paths:
            source = paths[0]
        elif selection.mode is None or not cache_root:
            entry.update(status="not_found", reason="no_mapping" if selection.mode is None else "cache_root_unavailable")
            continue
        else:
            if index is None:
                index = CacheIndex(cache_root, exclude=directory)
            status, reason, source = index.resolve(row)
            if source is None:
                entry.update(status=status, reason=reason)
                continue
            if source.is_symlink() or not contained(source, index.root):
                entry.update(status="unreadable", reason="unsafe_source_path")
                continue
        item = stage_media(source, directory, lid, kind, selection)
        if item["status"] == "resolved":
            entry["files"] = [item.pop("path")]
            item["reason"] = "mapped" if paths else "resource_id_match"
            manifest["assets_directory"] = directory.name
        entry.update(item)
    manifest["unmatched_mapping_count"] = len(mapping.keys() - matched)
    return manifest


def export_media(rows, database, cache_root, output_path, *, platform=None):
    output_path = Path(output_path)
    directory = output_path.parent / (output_path.stem + ".assets-" + uuid.uuid4().hex[:16])
    manifest = _manifest(database)
    index = CacheIndex(cache_root, exclude=directory, index_windows_images=platform == "windows") if cache_root else None
    for row in rows:
        kind = MEDIA_TYPES.get(row["type_code"])
        if kind is None:
            continue
        images = _windows_forwarded_images(row["_raw"]) if platform == "windows" and row["type_code"] == 4 else None
        if images == []:
            continue
        attachment = (_export_attachment(row, index, directory, kind) if images is None
                      else _export_forwarded_images(images, index, directory))
        entry = _entry(manifest, row, kind)
        entry.update(attachment)
        if entry["files"]:
            manifest["assets_directory"] = directory.name
        manifest["entries"].append(entry)
    return manifest
