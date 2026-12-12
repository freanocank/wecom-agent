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
    from .media_selection import MediaSelection, stage_media
    from .protobuf_fields import fields, single_text
    from .windows_forwards import parse_forward
except ImportError:
    from local_io import atomic_output
    from media_selection import MediaSelection, stage_media
    from protobuf_fields import fields, single_text
    from windows_forwards import parse_forward

MEDIA_TYPES = {4: "image", 14: "image", 15: "file", 16: "voice", 29: "image"}
DIRECTORIES = {14: ("Images", "Image"), 4: ("Images", "Image"), 15: ("Files", "File"),
               16: ("Voices", "Voice"), 29: ("Emotions", "Emotion")}
HEX_ID = re.compile(r"[0-9a-fA-F]{32}\Z")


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
    try:
        payload = fields(row["_raw"])
    except ValueError:
        return None
    return _resource_fields(payload, int(row["type_code"]))


def _resource_fields(payload, ct):
    identifier = single_text(payload, 6 if ct == 29 else 10)
    name = single_text(payload, 2) if ct != 29 else ""
    if not HEX_ID.fullmatch(identifier):
        return None
    if name and (name in (".", "..") or any(c in name for c in ("/", "\\", "\x00"))):
        return None
    return identifier.lower(), name


def _fingerprint(path):
    return _stat_signature(path.stat())


def _stat_signature(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _digest(path, algorithm="sha256"):
    before = _fingerprint(path)
    digest = hashlib.new(algorithm, usedforsecurity=algorithm != "md5")
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    if before != _fingerprint(path):
        raise OSError("cache file changed during read")
    return digest.digest()


def _unique_source(paths, reason):
    try:
        if len(paths) > 1 and len({_digest(path) for path in paths}) > 1:
            return "ambiguous", "multiple_distinct_cached_files", None
    except OSError:
        return "not_found", "cache_changed_or_unreadable", None
    return "resolved", reason, min(paths)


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

    def resolve(self, row):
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
        if not paths:
            return "not_found", "resource_not_cached", None
        return _unique_source(paths, "resource_id_match")

    def resolve_forwarded_image(self, identifier, sizes, max_bytes):
        """For this profile only, field 10 identifies the original by its content MD5."""
        expected_md5 = bytes.fromhex(identifier)
        indexed = {p for sub in DIRECTORIES[14] for p in self.by_id.get((sub, identifier), ())}
        # Without a declared size only try the resource ID, never scan the entire cache.
        flat = (p for size in sizes for p in self.windows_images_by_size.get(size, ()) if p not in indexed)
        unreadable_candidate = False
        too_large = False
        for candidates in (indexed, flat):
            matches = []
            for path in candidates:
                try:
                    if path.is_symlink() or not contained(path, self.root):
                        continue
                    size = path.stat().st_size
                    if sizes and size not in sizes:
                        continue
                    if max_bytes is not None and size > max_bytes:
                        too_large = True
                        continue
                    if _digest(path, "md5") == expected_md5:
                        matches.append(path)
                except OSError:
                    unreadable_candidate = True
            if matches:
                return _unique_source(matches, "windows_original_size_md5" if sizes else "windows_original_md5")
        if too_large:
            return "excluded", "size_limit", None
        reason = "cache_changed_or_unreadable" if unreadable_candidate else "resource_not_cached"
        return "not_found", reason, None


def copy_cached(source, cache_root, destination_root, *, image=False):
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


def _export_attachment(row, index, directory, kind, selection):
    if index is None:
        return {"status": "not_found", "reason": "cache_root_unavailable"}
    status, reason, source = index.resolve(row)
    if source is None:
        return {"status": status, "reason": reason}
    if selection is not None:
        if source.is_symlink() or not contained(source, index.root):
            return {"status": "unreadable", "reason": "unsafe_source_path"}
        return _stage_attachment(source, directory, str(row["local_id"]), kind, selection, reason)
    try:
        relative = copy_cached(source, index.root, directory, image=kind == "image")
    except (ValueError, OSError):
        return {"status": "not_found", "reason": "cache_changed_unreadable_or_unsafe"}
    if relative is None:
        return {"status": "encrypted_unsupported", "reason": "unrecognized_or_encrypted_image"}
    return {"status": status, "reason": reason, "files": [(Path(directory.name) / relative).as_posix()]}


def _stage_attachment(source, directory, token, kind, selection, reason, *, checksum=None):
    item = stage_media(source, directory, token, kind, selection, expected_md5=checksum)
    item["files"] = []
    if item["status"] == "resolved":
        item["files"].append(item.pop("path"))
        item["reason"] = reason
    return item


def _forwarded_image(raw, index, directory, token, selection):
    try:
        payload = fields(raw)
    except ValueError:
        return {"status": "unsupported", "reason": "invalid_image_payload", "files": []}
    reference = _resource_fields(payload, 14)
    if reference is None:
        return {"status": "unsupported", "reason": "unsupported_message_profile", "files": []}
    if index is None:
        return {"status": "not_found", "reason": "cache_root_unavailable", "files": []}
    identifier, _ = reference
    sizes = {size for number in (4, 19) for size in payload.get(number, ())
             if isinstance(size, int) and size > 0}
    status, reason, source = index.resolve_forwarded_image(identifier, sizes, selection.max_bytes)
    if source is None:
        return {"status": status, "reason": reason, "files": []}
    # stage_media checks the digest of the exact bytes it writes, including for inline HTML.
    return _stage_attachment(source, directory, token, "image", selection, reason, checksum=identifier)


def _export_forwarded_images(record, index, directory, lid, selection):
    items = []
    for path, raw in record.images:
        token = lid + "/" + ".".join(map(str, path))
        item = _forwarded_image(raw, index, directory, token, selection)
        items.append({"child_path": list(path), **item})
    files = [file for item in items for file in item["files"]]
    if files and len(files) < len(items):
        status, reason = "partial", "embedded_images_partially_resolved"
    elif record.issues:
        status = "partial" if files else "unsupported"
        reason = "incomplete_forward"
    elif len(files) == len(items):
        status, reason = "resolved", "embedded_images_resolved"
    elif len({item["status"] for item in items}) == 1:
        status, reason = items[0]["status"], items[0]["reason"]
    else:
        status, reason = "unresolved", "embedded_images_unresolved"
    entry = {"status": status, "reason": reason, "files": files, "items": items}
    if record.issues:
        entry["issues"] = [{"child_path": list(path), "reason": reason} for path, reason in record.issues]
    return entry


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


def _selected_kind(row, mapped):
    kind = MEDIA_TYPES.get(row["type_code"])
    if mapped:
        # A manually supplied video may be attached to a composite message.
        return "image" if kind == "image" and row["type_code"] != 4 else "media"
    if kind == "image":
        return kind
    if kind == "file":
        reference = resource(row)
        if reference and Path(reference[1]).suffix.lower() in (".mp4", ".m4v", ".webm"):
            return "video"
    return None


def _skip_message(entry, record, status, reason):
    """Keep per-picture totals even when a parent filter rules out cache access."""
    entry.update(status=status, reason=reason)
    if record is not None:
        entry["items"] = [{"child_path": list(path), "status": status, "reason": reason, "files": []}
                          for path, _ in record.images]


def asset_directory(output_path):
    output_path = Path(output_path)
    return output_path.parent / (output_path.stem + ".assets-" + uuid.uuid4().hex[:16])


def export_media(rows, database, cache_root, output_path, *, platform=None):
    """Legacy Python entry point for callers that pass the transcript filename."""
    return export_selected(rows, database, cache_root, asset_directory(output_path), None, {}, platform=platform)


def export_selected(rows, database, cache_root, directory, selection, mapping, *, platform=None):
    """Use parent filters and mappings before resolving any child. None selects legacy media."""
    manifest = _manifest(database)
    if selection is not None:
        manifest["source"] = "wecom-local-media"
    image_selection = selection or MediaSelection("images")
    matched = set()
    index = None
    for row in rows:
        lid = str(row["local_id"])
        paths = mapping.get(lid, ())
        if paths:
            matched.add(lid)
        kind = MEDIA_TYPES.get(row["type_code"]) if selection is None else _selected_kind(row, bool(paths))
        if kind is None:
            continue
        record = None
        if not paths and platform == "windows" and row["type_code"] == 4:
            record = parse_forward(row["_raw"])
            if record is not None and not record.images and not record.issues:
                continue
        entry = _entry(manifest, row, kind)
        manifest["entries"].append(entry)
        if selection is not None:
            if ((kind != "media" and not selection.allows(kind))
                    or not selection.matches(row["sender"], row["sender_id"], row["time"], lid)):
                _skip_message(entry, record, "excluded", "selection")
                continue
            if len(paths) > 1:
                entry.update(status="ambiguous", reason="multiple_mapped_candidates")
                continue
            if not paths and selection.mode is None:
                _skip_message(entry, record, "not_found", "no_mapping")
                continue
        if paths:
            expected_kind = None if kind == "media" else kind
            entry.update(_stage_attachment(paths[0], directory, lid, expected_kind, selection, "mapped"))
        else:
            if index is None and cache_root:
                index = CacheIndex(cache_root, exclude=directory,
                                   index_windows_images=platform == "windows" and image_selection.allows("image"))
            if record is not None:
                entry.update(_export_forwarded_images(record, index, directory, lid, image_selection))
            else:
                entry.update(_export_attachment(row, index, directory, kind, selection))
        if entry["files"]:
            manifest["assets_directory"] = directory.name
    if selection is not None:
        manifest["unmatched_mapping_count"] = len(mapping.keys() - matched)
    return manifest
