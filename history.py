"""Local history over the existing authorized platform adapters."""

import json
import os
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import history_core
import history_native
from decrypt.local_query import resolve_conversation
from decrypt.media_manifest import (
    CacheIndex,
    _digest,
    contained,
    image_suffix,
    resource,
)


class Source:
    def __init__(self, store, profile, cache, snapshot=None):
        self.store = store
        self.account = ["wecom", store.platform, str(profile)]
        self.cache = cache
        self.index = None
        self.media_rows = {}
        self.coverage = {"source": "wecom", "platform": store.platform, "snapshot_mtime": snapshot}

    def resolve(self, names):
        if not names:
            return []
        conversations = self.store.conversations()
        return sorted({resolve_conversation(name, conversations)["id"] for name in names})

    def lookup(self, raw):
        if self.index is None:
            self.index = CacheIndex(self.cache())
        status, reason, path = self.index.resolve(raw)
        if path and (path.is_symlink() or not contained(path, self.index.root)):
            raise PermissionError("Unsafe media path.")
        return status, reason, path

    def rows(self, targets, since, until, action):
        types = {"files": [15], "media": [14, 16]}.get(action)
        for target in targets or [None]:
            for raw in self.store.iter_messages(conversation=target, since=since, until=until, types=types):
                cid, ct = raw["conv_id"], raw["type_code"]
                sid, lid = str(raw["server_id"] or "0"), str(raw["local_id"])
                ts = int(raw["send_time"])
                key = ["server", sid] if sid not in ("0", "-1") else ["local", lid]
                mid = "message_" + history_core.digest([self.account, cid, key])[:32]
                kind = {"文本": "text", "图片": "image", "文件": "file", "语音": "voice"}.get(
                    raw["type"], raw["type"]
                )
                row = {
                    "id": mid,
                    "conversation_id": cid,
                    "conversation": raw["conversation"],
                    "type": raw["type"],
                    "type_code": str(ct),
                    "kind": kind,
                    "sender": raw["sender"],
                    "local_id": lid,
                    "server_id": sid,
                    "sender_id": str(raw["sender_id"]),
                    "time": raw["time"],
                    "timestamp": ts // 1000 if ts > 20000000000 else ts,
                    "content": raw["content"],
                }
                refid = raw.get("_quoted_server_id")
                if not refid and isinstance(raw["_raw"], bytes) and ct in (4, 10, 20, 105, 123):
                    from decrypt.export_wxwork import _extract_json

                    data = _extract_json(raw["_raw"])
                    if isinstance(data, dict):
                        refid = data.get("reply_to_server_id") or data.get("quoted_server_id")
                if refid and str(refid) not in ("0", "-1") and str(refid).lstrip("-").isdigit():
                    row["quoted_server_id"] = str(refid)
                if ct == 15:
                    ref = resource(raw)
                    row["filename"] = (
                        ref[1] if ref and ref[1] else raw["content"].removeprefix("[文件]").strip()
                    )
                if action == "media" or (action == "files" and ct == 15):
                    self.media_rows[mid] = raw
                yield row

    def file_info(self, row):
        status, reason, path = self.lookup(self.media_rows[row["id"]])
        row["cache"] = {"status": status, "reason": reason}
        if path:
            row.update(bytes=path.stat().st_size, file_hash=_digest(path).hex())

    def media(self, row):
        status, reason, path = self.lookup(self.media_rows[row["id"]])
        if not path:
            return {"media_status": status, "reason": reason}
        with path.open("rb") as stream:
            data = stream.read(10 * 1024 * 1024 + 1)
        if len(data) > 10 * 1024 * 1024:
            raise ValueError("media_too_large")
        if row["kind"] == "image":
            if not image_suffix(data[:16]):
                raise ValueError("unsupported_image")
            return history_native.ocr(data)
        shared = (
            Path.home()
            / ".codex/skills/wechat-data-export/.venv"
            / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        )
        python = os.environ.get("WECOM_VOICE_PYTHON") or (str(shared) if shared.is_file() else sys.executable)
        try:
            proc = subprocess.run(
                [python, "-I", str(Path(__file__).with_name("history_voice.py"))],
                input=data,
                capture_output=True,
                timeout=180,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise ValueError("voice_timeout") from None
        if proc.returncode:
            raise ValueError("voice_backend_or_format_unavailable")
        return json.loads(proc.stdout)


def run(**options):
    import server

    local = server._local_module()
    if server._PLAT == "windows":
        store = local._store(server._win_key())
        with closing(store.conn):
            return history_core.run(Source(store, local._data_dir(), lambda: local._cache("")), **options)
    with closing(local._conn(local.INFO)) as conn:
        source = Source(
            local._store(conn),
            [os.environ.get("WECOM_PROFILE"), os.path.realpath(local.INFO)],
            local._caches,
            int(os.stat(local.INFO).st_mtime),
        )
        return history_core.run(source, **options)


if __name__ == "__main__":
    print(json.dumps(run(**json.load(sys.stdin)), ensure_ascii=False))
