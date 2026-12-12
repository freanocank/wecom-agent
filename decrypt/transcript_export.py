"""Conversation-scoped transcript exports with relative local media references."""

import csv
import html
import json
import shutil
from collections import Counter
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote

try:
    from .local_io import atomic_output
    from .local_query import public_message
    from .media_manifest import asset_directory, export_selected
    from .media_selection import MediaSelection, load_media_map, media_markup
except ImportError:
    from local_io import atomic_output
    from local_query import public_message
    from media_manifest import asset_directory, export_selected
    from media_selection import MediaSelection, load_media_map, media_markup


def _markdown(value):
    result = str(value)
    for character in "\\`*_{}[]()<>#!|":
        result = result.replace(character, "\\" + character)
    return result


def _notice(text, output_format):
    if output_format == "html":
        return "<div><small>" + html.escape(text) + "</small></div>\n"
    return text + "\n\n"


def _status_text(item):
    reasons = {"size_limit": "超过大小上限", "no_mapping": "未指定原件",
               "digest_mismatch": "原件校验失败"}
    labels = {"excluded": "未选入", "not_found": "未找到本地原件", "ambiguous": "匹配到多个文件",
              "missing": "未找到原件", "unsupported": "暂不支持此消息格式",
              "unreadable": "无法读取原件", "encrypted_unsupported": "无法读取原件"}
    return reasons.get(item["reason"]) or labels.get(item["status"], item["status"])


def _render_attachments(entry, output_format, inline_root):
    kind = entry["kind"]
    items = entry.get("items") if entry["reason"] not in ("selection", "no_mapping") else None
    if items and len(entry["files"]) < len(items):
        yield _notice(f'转发图片已导出 {len(entry["files"])}/{len(items)} 张', output_format)
    if items is None:
        items = [entry]
    for item in items:
        for path in item["files"]:
            url = quote(path, safe="/")
            if output_format == "html":
                if kind in ("image", "video"):
                    yield from media_markup(kind, path, inline_root)
                else:
                    yield '<a download href="' + html.escape(url, quote=True) + '">' + html.escape(Path(path).name) + '</a>\n'
            elif output_format == "markdown":
                yield ("![本地图片]" if kind == "image" else "[本地附件]") + "(" + url + ")\n\n"
            else:
                yield "本地附件: " + path + "\n"
        if item["status"] != "resolved":
            if "child_path" in item:
                position = ".".join(map(str, item["child_path"]))
                yield _notice(f"子消息 {position} · {_status_text(item)}", output_format)
            elif output_format == "html":
                yield _notice(_status_text(item), output_format)
            else:
                yield f'[{item["status"]}: {item["reason"]}]\n'
    for issue in entry.get("issues", ()):
        position = ".".join(map(str, issue["child_path"]))
        reason = "转发层数超过上限" if issue["reason"] == "forward_depth_limit" else "无法解析转发内容"
        yield _notice(f"子消息 {position} · {reason}", output_format)


def render(rows, output_format, title, entries, inline_root=None):
    media = {(e["message"]["table"], str(e["message"]["conversation_id"]), str(e["message"]["local_id"])): e
             for e in entries}
    if output_format == "html":
        counts = Counter(e["kind"] for e in entries for _ in e["files"])
        summary = f'{len(rows)} 条消息 · {counts["image"]} 张图片 · {counts["video"]} 段视频'
        yield ('<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
               '<meta name="viewport" content="width=device-width,initial-scale=1">'
               '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; img-src \'self\' file: data:; '
               'media-src \'self\' file: data:; style-src \'unsafe-inline\'">'
               '<title>' + html.escape(title) + '</title><style>'
               'body{font:16px/1.65 system-ui;max-width:45rem;margin:2rem auto;padding:0 1rem;'
               'overflow-wrap:anywhere;color:#182e46;background:#f2f6fa}'
               'h1{font-size:clamp(1.45rem,4vw,1.8rem);margin:0}body>p{margin:.5rem 0 1.75rem;color:#4b6381;font-size:.9rem}'
               'article{border:1px solid #dae3ed;background:white;border-radius:.7rem;margin:.55rem 0;padding:.85rem 1.1rem}'
               'header{display:flex;align-items:baseline;gap:.6rem;flex-wrap:wrap;font-size:.9rem}'
               'time{margin-left:auto;font-size:.82rem;font-variant-numeric:tabular-nums}'
               'h2{display:flex;align-items:center;gap:.8rem;font-size:.82rem;color:#4b6381;margin:1.6rem 0 .6rem}'
               'h2::after{content:"";height:1px;flex:1;background:#cddae9}'
               'pre{font:inherit;white-space:pre-wrap;overflow-wrap:anywhere;margin:.4rem 0}'
               'img,video{display:block;max-width:100%;max-height:72vh;height:auto;border-radius:.45rem;margin:.6rem 0 .15rem}'
               'video{width:100%;background:#182e46}time,small{color:#4b6381}'
               'header span{background:#edf4ff;color:#18589d;padding:.05rem .48rem;border-radius:.32rem;font-size:.79rem}'
               ':focus-visible{outline:3px solid #18589d;outline-offset:3px}</style><h1>'
               + html.escape(title) + '</h1><p>' + summary + '</p>\n')
    else:
        yield (_markdown(title) if output_format == "markdown" else title) + "\n\n"
    previous_day = None
    for row in rows:
        label = f"[{row['time']}] {row['sender']} [{row['type']}]"
        entry = media.get((row["table"], str(row["conv_id"]), str(row["local_id"])))
        if output_format == "html":
            day, _, clock = row["time"].partition(" ")
            if day != previous_day:
                yield f"<h2>{html.escape(day)}</h2>"
                previous_day = day
            media_type = row["type"]
            content = row["content"]
            if entry and entry["kind"] == "video":
                media_type = "视频"
                content = content.removeprefix("[文件] ")
            if entry and content in ("[图片]", "[表情]", "[视频]", "[语音]", "[文件]"):
                content = ""
            badge = f"<span>{html.escape(media_type)}</span>" if media_type != "文本" else ""
            yield (f'<article><header><b>{html.escape(row["sender"])}</b>{badge}'
                   f'<time>{html.escape(clock)}</time></header>')
            if content:
                yield f"<pre>{html.escape(content)}</pre>\n"
        elif output_format == "markdown":
            yield "**" + _markdown(label) + "**\n\n" + _markdown(row["content"]) + "\n\n"
        else:
            yield label + "\n" + row["content"] + "\n"
        if entry:
            yield from _render_attachments(entry, output_format, inline_root)
        yield "</article>\n" if output_format == "html" else "\n"
    if output_format == "html":
        yield "</html>\n"


def _sidecar(output_path):
    manifest_path = output_path.with_suffix(".media.json")
    if manifest_path == output_path:
        return output_path.with_name(output_path.name + ".media.json")
    return manifest_path


def export_chat(store, database, conversation, output_path, *, days=None, output_format=None,
                with_media=False, cache_root=None, selection=None, media_map=None):
    target = store.target(conversation)
    output_path = Path(output_path).expanduser().absolute()
    if output_path.resolve() == Path(database).resolve() or output_path.suffix.lower() == ".db":
        raise ValueError("导出文件不能覆盖消息数据库")
    output_format = output_format or {".md": "markdown", ".html": "html", ".htm": "html",
                                      ".json": "json", ".csv": "csv"}.get(output_path.suffix.lower(), "txt")
    if output_format not in ("txt", "markdown", "html", "json", "csv"):
        raise ValueError("不支持的导出格式")
    selection = selection or MediaSelection()
    if selection.single_file and output_format != "html":
        raise ValueError("--single-file 仅用于 HTML")
    selected = selection.mode is not None or media_map is not None
    if with_media and (selected or selection.single_file):
        raise ValueError("旧版 --with-media 需单独使用，图片和视频请使用 --media all")
    destinations = {output_path.resolve()}
    if not selection.single_file:
        destinations.add(_sidecar(output_path).resolve())
    if media_map and Path(media_map).expanduser().resolve() in destinations:
        raise ValueError("导出不能覆盖媒体映射")
    try:
        mapping = load_media_map(media_map)
    except (ValueError, OSError) as exc:
        raise ValueError(f"媒体映射不可用，{exc}") from exc
    if any(path.resolve() in destinations for paths in mapping.values() for path in paths):
        raise ValueError("导出不能覆盖媒体原件")
    rows = list(store.iter_messages(conversation=target["id"], days=days))
    staging = TemporaryDirectory(prefix="wecom-export-") if selection.single_file else nullcontext()
    with staging as temporary:
        inline_root = Path(temporary) if temporary else None
        directory = asset_directory((inline_root or output_path.parent) / output_path.name)
        complete = False
        try:
            manifest = None
            if selected or with_media:
                manifest = export_selected(rows, database, cache_root, directory, selection if selected else None,
                                           mapping, platform=store.platform)
            result = _publish(rows, target, output_path, output_format, manifest, inline_root)
            complete = True
            return result
        finally:
            if (selected or with_media) and not temporary and directory.is_dir() and (not complete or not any(directory.iterdir())):
                shutil.rmtree(directory)


def _publish(rows, target, output_path, output_format, manifest, inline_root):
    entries = manifest["entries"] if manifest else []
    with atomic_output(output_path, newline="" if output_format == "csv" else None) as stream:
        if output_format == "json":
            json.dump([public_message(r) for r in rows], stream, ensure_ascii=False, indent=2)
        elif output_format == "csv":
            stream.write("\ufeff")
            columns = ["time", "conversation", "conv_id", "sender", "sender_id", "type", "type_code", "content", "table", "local_id", "server_id"]
            writer = csv.DictWriter(stream, fieldnames=columns, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        else:
            stream.writelines(render(rows, output_format, target["name"], entries, inline_root))
    manifest_path = _sidecar(output_path) if manifest and not inline_root else None
    if manifest_path:
        with atomic_output(manifest_path) as stream:
            json.dump(manifest, stream, ensure_ascii=False, indent=2)
    return {"conversation": target, "messages": len(rows), "out": str(output_path),
            "format": output_format, "manifest": str(manifest_path) if manifest_path else None,
            "assets_directory": manifest["assets_directory"] if manifest_path else None,
            "single_file": bool(inline_root),
            "unmatched_mapping_count": manifest.get("unmatched_mapping_count", 0) if manifest else 0,
            "media": dict(Counter(e["status"] for e in entries)),
            "media_items": dict(Counter(item["status"] for e in entries for item in e.get("items", [e])))}


def export_all(store, output, *, days=None, chinese_headers=False):
    """Stream both legacy exports without loading the entire history into RAM."""
    output = Path(output).expanduser()
    columns = ["time", "conversation", "conv_id", "sender", "sender_id", "type", "type_code", "content", "table", "local_id", "server_id"]
    headers = ["时间", "会话", "会话ID", "发送者", "发送者ID", "类型", "type码", "正文", "来源表", "本地消息ID", "服务端消息ID"] if chinese_headers else columns
    count = 0
    with atomic_output(output / "messages.json") as jf, atomic_output(output / "messages.csv", newline="") as cf:
        cf.write("\ufeff")
        writer = csv.writer(cf)
        writer.writerow(headers)
        jf.write("[\n")
        for row in store.iter_messages(days=days):
            writer.writerow([row.get(c) for c in columns])
            if count:
                jf.write(",\n")
            json.dump(public_message(row), jf, ensure_ascii=False)
            count += 1
        jf.write("\n]\n")
    return {"messages": count, "out": str(output), "files": ["messages.json", "messages.csv"]}
