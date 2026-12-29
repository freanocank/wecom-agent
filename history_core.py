"""Account-bound local history. Shared contract, no network or global message cache."""

import base64
import json
import os
import re
import sqlite3
import time
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def token(scope, key):
    return base64.urlsafe_b64encode(json.dumps([scope, key]).encode()).decode()


def unpack(scope, value):
    try:
        check, key = json.loads(base64.urlsafe_b64decode(value))
        if scope == check and isinstance(key, list):
            return key
    except (ValueError, TypeError, RecursionError):
        pass
    raise ValueError("Invalid cursor or changed account, dates or filters.")


def window(start, end):
    first = datetime.strptime(start, "%Y-%m-%d")
    stop = (
        datetime.strptime(end, "%Y-%m-%d") + timedelta(days=1) if end else datetime.now() + timedelta(seconds=1)
    )
    if first >= stop:
        raise ValueError("Invalid date range.")
    return int(first.timestamp()), int(stop.timestamp())


def state(account):
    root = Path.home() / ".local" / "share" / "chat-history" / digest(account)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = root / "history.sqlite3"
    if root.is_symlink() or path.is_symlink() or (path.exists() and path.stat().st_nlink != 1):
        raise PermissionError("Unsafe state path")
    if hasattr(os, "getuid") and (root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o077):
        raise PermissionError("History state directory must be private")
    os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
    return sqlite3.connect(path, timeout=10)


def sync(conn, scope, rows, revision, high, limit):
    """Immutable revisions. Reusing a checkpoint replays its unacknowledged changes."""
    conn.execute("BEGIN IMMEDIATE")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS revisions (rev INTEGER PRIMARY KEY, scope TEXT, parent INTEGER, high INTEGER)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS changes (rev INTEGER, id TEXT, fingerprint TEXT, PRIMARY KEY(rev,id))"
    )
    previous = dict(
        conn.execute(
            """
        WITH RECURSIVE lineage(rev,parent) AS (
          SELECT rev,parent FROM revisions WHERE rev=? AND scope=?
          UNION ALL SELECT r.rev,r.parent FROM revisions r JOIN lineage l ON r.rev=l.parent
        ) SELECT id,fingerprint FROM changes JOIN lineage USING(rev) ORDER BY rev
    """,
            (revision, scope),
        )
    )
    changed = []
    for row in rows:
        fingerprint = digest(row)
        if previous.get(row["id"]) != fingerprint:
            changed.append((row, fingerprint))
            if len(changed) > limit:
                break
    page = changed[:limit]
    if page or not revision:
        high = max([high] + [r["timestamp"] for r, _ in page])
        revision = conn.execute(
            "INSERT INTO revisions(scope,parent,high) VALUES(?,?,?)", (scope, revision, high)
        ).lastrowid
        conn.executemany("INSERT INTO changes VALUES(?,?,?)", [(revision, r["id"], fp) for r, fp in page])
    conn.commit()
    return {
        "messages": [dict(r, change="updated" if r["id"] in previous else "new") for r, _ in page],
        "checkpoint": token(scope, [revision]),
        "has_more": len(changed) > limit,
    }


def read_checkpoint(conn, scope, cursor):
    if not cursor:
        return 0, 0
    key = unpack(scope, cursor)
    if len(key) == 1 and type(key[0]) is int and 0 < key[0] < 2**63:
        row = conn.execute("SELECT high FROM revisions WHERE rev=? AND scope=?", (key[0], scope)).fetchone()
        if row:
            return key[0], row[0]
    raise ValueError("Checkpoint unavailable. Start a new sync.")


def searchable(row):
    parts = [row.get(k) for k in ("content", "filename", "transcript", "ocr", "quoted_content")]
    if row.get("app"):
        parts.extend(row["app"].get(k) for k in ("title", "description", "url", "summary"))
        parts.extend(str(it) for it in row["app"].get("forwarded_items", []))
    return "\n".join(dict.fromkeys(str(t) for t in parts if t))


def timeline(rows, extra):
    rules = [
        ("blocked", r"未完成|尚未|没完成|未交付|卡住|阻塞|延期|逾期|blocked|overdue|incomplete|not done"),
        ("pending", r"待确认|待拍板|待办|计划|预计|todo|pending|待验收|能否|[?？]"),
        ("decision", r"决定|定为|确定采用|最终方案|结论|decided|agreed"),
        ("completed", r"已完成|已交付|验收通过|已解决|completed|\bdone\b|delivered"),
    ]
    events = []
    for position, row in enumerate([*rows, *extra]):
        content = searchable(row)
        signal = next((name for name, pattern in rules if re.search(pattern, content, re.IGNORECASE)), None)
        if signal or position >= len(rows):
            events.append(dict(row, signal=signal or "reference"))
    return sorted(events, key=lambda r: (r["timestamp"], r["id"]), reverse=True)


def files(rows):
    names = Counter(r["filename"].casefold() for r in rows)
    versions = {}
    for r in rows:
        name = r["filename"].casefold()
        ident = r.get("declared_hash") or r.get("file_hash")
        if ident:
            versions.setdefault(name, set()).add(ident)
    for r in rows:
        name = r["filename"].casefold()
        r.update(same_name=names[name], distinct_known_versions=len(versions.get(name, ())))
    return rows


def ranked(rows, query, semantic, scope, account):
    """Private persistent index, explicitly requested. Rebuild when the input changes."""
    from history_native import vectors

    if not query.strip():
        raise ValueError("Supply a search phrase.")
    if not rows:
        return []
    docs = [searchable(r) for r in rows]
    with closing(state(account)) as conn, conn:
        conn.execute("CREATE TABLE IF NOT EXISTS indexed(scope TEXT PRIMARY KEY, stamp TEXT)")
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS docs USING fts5(scope UNINDEXED, mid UNINDEXED, body, tokenize='trigram')"
            )
        except sqlite3.OperationalError as exc:
            if "tokenizer" not in str(exc) and "no such module" not in str(exc):
                raise
            conn.execute("CREATE TABLE IF NOT EXISTS docs(scope TEXT, mid TEXT, body TEXT)")
        stamp = digest([(r["id"], t) for r, t in zip(rows, docs)])
        if conn.execute("SELECT stamp FROM indexed WHERE scope=?", (scope,)).fetchone() != (stamp,):
            conn.execute("DELETE FROM docs WHERE scope=?", (scope,))
            conn.executemany(
                "INSERT INTO docs VALUES(?,?,?)", [(scope, r["id"], t) for r, t in zip(rows, docs)]
            )
            conn.execute("INSERT OR REPLACE INTO indexed VALUES(?,?)", (scope, stamp))
        if not semantic:
            schema = conn.execute("SELECT sql FROM sqlite_master WHERE name='docs'").fetchone()[0]
            if len(query) < 3 or "fts5" not in schema.lower():
                return [r for r, body in zip(rows, docs) if query.casefold() in body.casefold()]
            ids = {
                x[0]
                for x in conn.execute(
                    "SELECT mid FROM docs WHERE scope=? AND body MATCH ?",
                    (scope, '"' + query.replace('"', '""') + '"'),
                )
            }
            return [r for r in rows if r["id"] in ids]
        conn.execute("CREATE TABLE IF NOT EXISTS vectors(key TEXT PRIMARY KEY, vector TEXT)")
        keys = [
            digest([scope, t, os.getenv("CHAT_EMBED_MODEL"), bool(re.search("[一-鿿]", query))]) for t in docs
        ]
        cache = {}
        for key in set(keys):
            hit = conn.execute("SELECT vector FROM vectors WHERE key=?", (key,)).fetchone()
            if hit:
                cache[key] = json.loads(hit[0])
        missing = {k: t for k, t in zip(keys, docs) if k not in cache}
        conn.commit()
        encoded = vectors([query, *missing.values()])
        q = encoded[0]
        for k, v in zip(missing, encoded[1:]):
            cache[k] = v
            conn.execute("INSERT OR REPLACE INTO vectors VALUES(?,?)", (k, json.dumps(v)))
        for row, key in zip(rows, keys):
            row["score"] = sum(x * y for x, y in zip(q, cache[key]))
        return sorted(rows, key=lambda r: r["score"], reverse=True)


def run(
    source,
    start,
    end="",
    conversations=None,
    action="search",
    keyword="",
    sender="",
    kind="",
    limit=50,
    cursor="",
    message_id="",
    radius=20,
    extension="",
    checkpoint="",
    overlap_hours=48,
    ids=None,
    extra=None,
    retry=False,
    cached=False,
):
    actions = {"search", "context", "files", "sync", "media", "index", "semantic", "project", "coverage"}
    if action not in actions or type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError("Unknown action or limit outside 1..200.")
    if not 0 <= radius <= 100 or not 0 <= overlap_hours <= 8760:
        raise ValueError("Invalid radius or overlap.")
    if cursor and action in {"sync", "context", "coverage"} or checkpoint and action != "sync":
        raise ValueError("Unexpected pagination option.")
    if action == "context" and (
        extension or not message_id or len(conversations or []) != 1 or keyword or sender or kind or ids
    ):
        raise ValueError("Context needs one conversation, a message_id and no message filters.")
    if action == "media" and (not conversations or limit > 20 or keyword):
        raise ValueError(
            "Media needs explicit conversations, limit <=20 and no keyword. Use cached search afterwards."
        )
    if extra and (
        action != "project"
        or any(
            not isinstance(x, dict)
            or not x.get("source")
            or not isinstance(x.get("id"), str)
            or not isinstance(x.get("content"), str)
            or type(x.get("timestamp")) is not int
            for x in extra
        )
    ):
        raise ValueError("Project evidence requires source, id, timestamp and content.")
    since, until = window(start, end)
    targets = source.resolve(conversations or [])
    scope = digest(
        [source.account, action, start, end, targets, sender, kind, extension, keyword, ids, extra, cached]
    )
    boundary = None
    if cursor:
        key = unpack(scope, cursor)
        if (
            len(key) != 4
            or type(key[0]) is not int
            or type(key[2]) is not int
            or not isinstance(key[3], str)
            or type(key[1]) not in (float, int)
        ):
            raise ValueError("Bad cursor")
        until = min(until, key[0])
        boundary = tuple(key[1:])
    if checkpoint:
        with closing(state(source.account)) as conn:
            revision, high = read_checkpoint(conn, scope, checkpoint)
        since = max(since, high - overlap_hours * 3600)
    else:
        revision = high = 0
    if ids is not None and not ids:
        raise ValueError("An empty ID selection would match every message. Omit ids to select all.")
    if sender and not sender.strip():
        raise ValueError("Non-empty sender required.")
    rows = {}
    identities = set()
    duplicates = 0
    for r in source.rows(targets, since, until, action):
        if sender and sender == r["sender"]:
            identities.add(r["sender_id"])
            if len(identities) > 1:
                raise ValueError("Ambiguous sender. Choose sender ID: " + ", ".join(sorted(identities)))
        if sender and sender not in (r["sender"], r["sender_id"]):
            continue
        if kind and kind not in (r["kind"], r["type"], str(r["type_code"])):
            continue
        if ids and r["id"] not in ids:
            continue
        if action == "media" and r["kind"] not in ("image", "voice"):
            continue
        if action == "files" and not r.get("filename"):
            continue
        if extension and not r.get("filename", "").casefold().endswith("." + extension.lstrip(".").casefold()):
            continue
        if action == "files" and keyword and keyword.casefold() not in searchable(r).casefold():
            continue
        if r["id"] in rows:
            duplicates += 1
            continue
        rows[r["id"]] = r
    ordered = sorted(rows.values(), key=lambda r: (r["timestamp"], r["id"]))
    report = dict(
        source.coverage,
        since=since,
        until_exclusive=until,
        scanned_unique=len(ordered),
        duplicates=duplicates,
        latest_matched=ordered[-1]["timestamp"] if ordered else None,
        notice="Local observations only. Absence does not prove deletion or completeness.",
    )
    if action == "files":
        if hasattr(source, "file_index"):
            source.file_index(ordered)
        if hasattr(source, "file_info"):
            for row in ordered:
                source.file_info(row)
        report["cache_status"] = dict(
            Counter(
                r.get("cache", {}).get("status") or r.get("cache", {}).get("error", "unknown") for r in ordered
            )
        )
    if action == "coverage":
        if keyword:
            raise ValueError("Use search for keyword queries.")
        return {
            "coverage": report,
            "by_kind": dict(Counter(r["kind"] for r in ordered)),
            "unknown_senders": sum(not r["sender_id"] for r in ordered),
        }
    if ids:
        report["missing_requested_ids"] = sorted(set(ids) - rows.keys())
    if cached or action == "media":
        with closing(state(source.account)) as conn, conn:
            conn.execute("CREATE TABLE IF NOT EXISTS media(id TEXT PRIMARY KEY, result TEXT)")
            for row in ordered:
                hit = conn.execute("SELECT result FROM media WHERE id=?", (row["id"],)).fetchone()
                if hit:
                    row.update(json.loads(hit[0]))
    if keyword and action not in ("index", "semantic"):
        ordered = [r for r in ordered if keyword.casefold() in searchable(r).casefold()]
    result = {"coverage": report}
    if action == "sync":
        with closing(state(source.account)) as conn:
            result.update(sync(conn, scope, ordered, revision, high, limit))
    elif action == "context":
        if message_id not in rows:
            raise ValueError("Message not found in this conversation and date range.")
        anchor = rows[message_id]
        pos = ordered.index(anchor)
        ref = anchor.get("quoted_server_id")
        quoted = next((r for r in ordered if ref and r["server_id"] == ref), None)
        result.update(
            messages=ordered[max(pos - radius, 0) : pos + radius + 1],
            anchor=message_id,
            quoted_original=quoted,
            has_before=pos > radius,
            has_after=pos + radius + 1 < len(ordered),
        )
    else:
        if action in ("semantic", "index"):
            index_scope = digest([targets, start, end, sender, kind, ids, cached, extension])
            ordered = ranked(ordered, keyword, action == "semantic", index_scope, source.account)
        elif action == "files":
            ordered = files(ordered)
        elif action == "project":
            selected = [
                r
                for r in extra or []
                if since <= r["timestamp"] < until and keyword.casefold() in searchable(r).casefold()
            ]
            ordered = timeline(ordered, selected)
            result["notice"] = "Signals require review. A mention is not proof of completion."

        def rank(r):
            return (r["score"] if action == "semantic" else 0, r["timestamp"], r["id"])

        ordered.sort(key=rank, reverse=True)
        if boundary:
            ordered = [r for r in ordered if rank(r) < boundary]
        page = ordered[:limit]
        if action == "media":
            with closing(state(source.account)) as conn:
                for r in page:
                    if r.get("media_status") == "ok" or (r.get("media_status") and not retry):
                        continue
                    try:
                        data = source.media(r)
                    except (ValueError, RuntimeError, ImportError, FileNotFoundError, TimeoutError) as exc:
                        data = {"media_status": str(exc) if isinstance(exc, ValueError) else type(exc).__name__}
                    r.update(data)
                    with conn:
                        conn.execute("INSERT OR REPLACE INTO media VALUES(?,?)", (r["id"], json.dumps(data)))
            result["media_status"] = dict(Counter(r["media_status"] for r in page))
            result["retry_ids"] = [r["id"] for r in page if r["media_status"] != "ok"]
        more = len(ordered) > limit
        result.update(
            messages=page, has_more=more, next_cursor=token(scope, [until, *rank(page[-1])]) if more else None
        )
    result["count"] = len(result["messages"])
    result["checked_at"] = int(time.time())
    return result
