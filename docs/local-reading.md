---
title: Local Reading
description: Decrypt and query authorized WeCom data on macOS or Windows without depending on online history APIs.
---

# Local Reading

The local track reads data from the operator's own signed-in WeCom desktop installation. It supports historical chat search, contact and conversation views, statistics, media export, and local document discovery.

## Choose the platform entry point

| Platform | Entry point | Shared core |
|---|---|---|
| macOS | `decrypt/macos/` | `decrypt/wxwork_crypto.py` and `decrypt/export_wxwork.py` |
| Windows | `decrypt/windows/` | `decrypt/wxwork_crypto.py` and `decrypt/export_wxwork.py` |

The shared crypto module validates candidate keys before decrypting a database. The platform-specific layer locates the WeCom files and coordinates the workflow.

## macOS workflow

Use a snapshot from an approved account. Select `WECOM_PROFILE` when multiple accounts are present. Verify the timestamp before relying on local results. If data is missing, use the official interface within the approved scope or obtain an authorized snapshot. Keep platform protections in place.

## Query local data

```bash
python3 decrypt/macos/wecom_local.py contacts [keyword]
python3 decrypt/macos/wecom_local.py conversations
python3 decrypt/macos/wecom_local.py members <conversation>
python3 decrypt/macos/wecom_local.py search <keyword>
python3 decrypt/macos/wecom_local.py stats
python3 decrypt/macos/wecom_local.py todo
python3 decrypt/macos/wecom_local.py calendar
python3 decrypt/macos/wecom_local.py media
python3 decrypt/macos/wecom_local.py openfile <name-or-keyword>
python3 decrypt/macos/wecom_local.py conversations --limit 100 --offset 0 --json
python3 decrypt/macos/wecom_local.py chat <conversation-id> --days 7 --limit 50 --json
python3 decrypt/macos/wecom_local.py export <conversation-id> --out decrypt/macos/export/chat.html --with-media
```

| Command | Result |
|---|---|
| `contacts` | Local contact fields filtered by an optional keyword |
| `conversations` | Conversation names, message counts, and latest timestamps |
| `members` | Participants ranked by message count for a matched conversation |
| `search` | Message time, conversation, sender, and body matches |
| `stats` | Totals and rankings by sender, conversation, message type, hour, and day |
| `todo` / `calendar` | Locally available todo and calendar records |
| `media` | Copies readable cached images and files into an export directory |
| `openfile` | Locates a chat file and extracts text when the format is supported |
| `chat` | Reads one uniquely identified conversation, newest first, with full message bodies |
| `export` | Writes a scoped TXT, Markdown, HTML, JSON or CSV transcript, optionally with local media |

## Pagination and identity

`conversations`, `search`, and `chat` accept `--limit 1..2000 --offset N --json`. Results include `count`, `total`, `offset`, `limit`, and `next_offset`; the final page has a null `next_offset`. CLI conversations/search retain their unlimited behavior when `--limit` is omitted. MCP defaults to 100 conversations or 50 messages. Queries stream database rows and retain only the selected search page. Search order is chronological; chat order is newest first, with the local message ID breaking timestamp ties.

`--days` must be a positive integer; omitting it includes all dates. Text bodies, repeated protobuf text fields, whitespace and line breaks are preserved. Searches cover the full decoded body, including its tail. Message results include database table, conversation ID, local ID and server ID. Use conversation IDs when names are duplicated: ambiguous names return candidates before reading, exporting or listing members.

## Conversation exports with media

```bash
python3 decrypt/macos/wecom_local.py export <conversation-id> --days 30 --out decrypt/macos/export/chat.md --with-media
python3 decrypt/macos/wecom_local.py export <conversation-id> --out decrypt/macos/export/chat.html --with-media
# Equivalent shared macOS exporter; legacy --db/--out-directory bulk JSON/CSV still works:
python3 decrypt/export_wxwork.py --db /path/to/Info.db --conversation <id> --out export/chat.html --with-media --cache-dir /path/to/Caches
```

The output extension selects the format (`.md`, `.html`/`.htm`, `.json`, `.csv`, otherwise TXT); `--format` can override it. `--with-media` adds a `<stem>.media.json` sidecar and a fresh `<stem>.assets-<export-id>/` directory when readable files exist. Move the transcript, sidecar and the exact directory named in `assets_directory` together. Earlier export directories remain available; a new date range never inherits the previous export's files. JSON/CSV rows can be joined to the sidecar by table, conversation ID and local message ID.

Each media entry records its database snapshot identity, message identity, kind, relative file paths, status and reason. It contains no raw message blob, remote URL, decryption key or absolute cache path. HTML escapes message text and displays readable images locally; Markdown embeds local images; TXT includes relative attachment paths. Files and voice are linked for local opening, without automatic playback or transcription. Files are copied with private permissions and atomic replacement; changing sources, traversal and cache symlinks are rejected.

The adapter uses these observed native payload profiles:

| Type | Payload | Local cache relation |
|---|---|---|
| 14, image | protobuf field 10 resource ID; field 2 optional original name | `Images/<month>/<resource-id>/<name>`; original preferred over thumbnail variants |
| 15, file | field 10 resource ID and field 2 original name | `Files/<month>/<resource-id>/<name>`; both ID and name must match |
| 16, voice | field 10 resource ID | `Voices` registered ID directory or filename |
| 29, emotion | field 6 resource ID | `Emotions` registered ID directory or filename |

Windows uses singular cache names (`Image`, `File`, `Voice`, `Emotion`). Ordinary media use resource IDs for lookup. See [forwarded pictures](#forwarded-pictures-on-windows) for the one observed profile that supplies a content checksum. Distinct files matching the same resource are `ambiguous`. Byte-identical copies can share a match.

The exporter recognizes JPEG, PNG, GIF and WebP by signature, including files with `.dat` names. The legacy exporter marks ordinary images it cannot decode as `encrypted_unsupported`. Missing files are `not_found` and unknown payloads are `unsupported`. The exporter only uses the local cache and any explicitly mapped files.

The corrected macOS type labels (14=image, 16=voice) and native cache relations were checked on WeCom 5.0.12. A temporary local smoke run decrypted Info.db/Session.db, including the live Session WAL, and checked 60 media messages: 33 resolved, 27 not cached. Only aggregate counts were recorded, and temporary private outputs were removed. Windows adapters and Win32 shared WAL reading are covered by synthetic fixtures in CI; no current native Windows account was used for this change.

## Choose pictures and videos

Use `--media all` for pictures and videos, `images` or `videos` for one kind, and `none` for messages only. With no media arguments, the original text-only default stays in effect. The legacy `--with-media` option above is a separate workflow that also copies files and voice.

```bash
python3 decrypt/macos/wecom_local.py export 101 --out chat.html --media all --single-file \
  --media-sender "陈宁" --media-start 2026-12-10 --media-end 2026-12-12 --media-max-mb 20
python3 decrypt/macos/wecom_local.py export 101 --out selected.html --media videos --media-id 23 --media-id 42
python3 decrypt/macos/wecom_local.py export 101 --out mapped.html --media-map files.json --single-file
```

The same options work with the Windows exporter and `decrypt/export_wxwork.py --conversation 101`. Use `--days` to limit the transcript. Media filters preserve all messages in that window.

- Repeat `--media-sender` for alternative exact display names or sender IDs. Repeat `--media-id` for alternative `local_id` values from this conversation. Combine filters to require every condition. Dates use the transcript's local calendar, including both endpoints. `--media-max-mb` limits each original file in MiB.
- Automatic matching uses the cache profiles above for images and video files sent as file messages. A file message needs its resource ID and original name. The exporter checks the media signature. It does not infer native video IDs from unrecognized message formats.
- For other videos or a saved copy, use a JSON object such as `{"22":"saved/menu.png","23":"saved/review.mp4"}`. Use only IDs from the current conversation. Relative paths start at the map's parent directory. A map by itself is an allowlist. Combining it with `--media` enables cache matching for unmapped messages. An explicit mapping always takes precedence.
- In HTML, `--single-file` embeds the selected assets using data URLs and cleans up temporary files. Without it, keep the linked assets and manifest together. MP4 and WebM playback depends on the browser's codec support. Images support JPEG, PNG, GIF and WebP. The exporter does not transcode or fetch remote content.
- Base64 adds roughly one third to the included file sizes. For many large recordings use linked assets or a smaller media window. Share a self-contained page only with people who should have the original files.

### Forwarded pictures on Windows

Use `--media images` or `--media all` for linked or single-file HTML, or use `--with-media` for the legacy export. For a recognized Windows type-4 forward, the exporter follows nested records up to eight levels and keeps pictures in message order. Text-only forwards do not generate image entries. Sender, date and message ID filters apply to the outer message. The size limit applies to each picture. A manual mapping for the outer message takes precedence over automatic extraction.

Only the observed forwarded-image profile uses field 10 as a content MD5. The exporter checks the bytes against that value. If a size is present in field 4 or 19, it can also find a matching file elsewhere under `Image` by size and digest. Without a size, it only checks candidates indexed by resource ID. Ordinary pictures keep their resource-ID lookup.

The result counts messages by status in `media`. A forward with some exported pictures and missing or unreadable content is `partial`. The `media_items` counts expand processed forwards into individual pictures. The HTML total counts displayed pictures, including repeated ones. HTML, Markdown and TXT show missing pictures at their original positions. A linked export also lists each picture in the manifest under `items`. A `child_path` of `[2, 3]` means the third message inside the second child. Malformed or deeper branches are listed under `issues` and do not inflate the picture count.

## Relocated data and multiple accounts

| Variable | Purpose |
|---|---|
| `WECOM_PROFILE` | macOS profile directory or its name under the default Profiles root |
| `WECOM_DATA_DIR` | Windows directory containing `message.db` |
| `WECOM_DECRYPTED_DIR` | Relocated decrypted root (macOS includes `Messages1/`; Windows contains `message.db`) |
| `WECOM_CACHE_DIR` | Explicit cache root containing the platform's media subdirectories |

Multiple native accounts require an explicit selection. Invalid overrides fail instead of silently selecting another account. Offline macOS queries can read the configured decrypted root without a running client or an available native profile; media resolution additionally needs its corresponding cache root.

## Database snapshots and incremental reads

Both platform decryptors read a stable main/WAL pair, validate WAL checksums, salts and commit boundaries, and apply only committed frames before decrypting native wxSQLite3 pages. Partial ciphertext pages are rejected rather than padded. SQLite integrity checks cover ordinary tables; custom ICU FTS virtual tables and their shadows are excluded because the desktop tokenizer is unavailable in standard Python. Any key, snapshot or structural integrity failure preserves the previous decrypted output. Plain SQLite inputs use the same snapshot path. Local queries open databases in read-only mode.

WeCom's wxSQLite3 AES-128 format has no page HMAC. WAL and b-tree checks detect transport/structural failures but do **not** authenticate arbitrary message contents. SQLCipher HMAC changes from WeChat Data Export are therefore not copied into this format.

The macOS monitor watches main-file and WAL changes, persists a profile-scoped local LID cursor only after output succeeds, and includes messages inserted later with the same or an earlier send time. This assumes native monotonically assigned LIDs; use `--all` after restoring or rebuilding a database. A legacy timestamp-only state replays its final timestamp boundary once when migrating. Windows monitoring retains its existing timestamp behavior; the new bounded queries and conversation exports are shared on both platforms.

## Windows workflow

Use the current user's approved local data. Select the exact account directory containing `message.db` with `WECOM_DATA_DIR`. Ownership checks reject redirected or unverified paths. Live access is restricted to the current Windows user and desktop session without elevation. Windows user identity alone cannot establish which business account is authorized. Stop on an identity or scope error. Never pass credentials in command arguments.

## Document and media behavior

`openfile` and `decrypt/read_doc.py` support plain text, CSV, Markdown, JSON, Excel workbooks, Word documents, and text-based PDFs when the optional parser dependency is available. Image files and scanned PDFs return a visual marker and path instead of fabricated text.

Optional parsing packages include `openpyxl`, `pdfplumber`, and `python-docx`. Optional voice transcription uses the separate `decrypt/macos/voice_transcribe.py` workflow.

## Data handling

Keep all private runtime files outside version control, including portable HTML with embedded media. Git ignore rules only cover known patterns. Keep them on the authorized device and review the [security rules](/security) before sharing diagnostics.
