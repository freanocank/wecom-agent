# WeCom Agent

[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-red.svg)](LICENSE)
[![Agent Skill](https://img.shields.io/badge/Agent%20Skill-Codex-blue.svg)](SKILL.md)
[![Python](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/)
[![CI](https://github.com/freanocank/wecom-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/freanocank/wecom-agent/actions/workflows/ci.yml)

[Documentation](https://wecom-agent.readthedocs.io/en/latest/) | English | [中文](README_ZH.md)

Search and export authorized WeCom chat history and cached media. Work with online documents and sheets through the official WeCom CLI. The local tools include database decryption.

This independent project is unaffiliated with Tencent. Confirm [access and data handling](SECURITY.md) with your organization before use.

[Online documents and sheets](#online-documents-and-sheets) · [MCP](#mcp) · [Safety](#safety) · [Troubleshooting](docs/troubleshooting.md)

## Capabilities

| Task | Capability | Status |
|---|---|---|
| Local history | Decrypt/export local chats, contacts, conversations, full-text search, stats, media export, local file discovery | Available |
| Online workspace | WecomTeam `wecom-cli` wrapper for documents, online sheets, smart sheets, todos, and other supported online APIs | Partially available, permission-dependent |
| Realtime interaction | WecomTeam Bot SDK WebSocket receive/reply path | Planned |

The legacy self-built app HTTP API is no longer the main path. Historical chat reading defaults to local decrypt; online write operations go through WecomTeam `wecom-cli`.

## Local Reading

The following examples query and export a local snapshot on macOS. Set `WECOM_PROFILE` if you have multiple accounts. Windows requires the selected account directory in `WECOM_DATA_DIR`.

```bash
PY=/opt/homebrew/bin/python3
$PY decrypt/macos/wecom_local.py stats
$PY decrypt/macos/wecom_local.py contacts <name>
$PY decrypt/macos/wecom_local.py search <query>
$PY decrypt/macos/wecom_local.py conversations --limit 100 --offset 0 --json
$PY decrypt/macos/wecom_local.py chat <conversation-id> --days 7 --limit 50 --json
$PY decrypt/macos/wecom_local.py export <conversation-id> --out decrypt/macos/export/chat.html --with-media
$PY decrypt/macos/wecom_local.py export <conversation-id> --out chat.html --media all --single-file --media-max-mb 20
$PY decrypt/macos/wecom_local.py members <conversation-id>
$PY decrypt/macos/monitor.py --poll 30
$PY decrypt/macos/voice_transcribe.py
```

Local queries preserve full text and line breaks. MCP conversation/message queries are paginated; duplicate conversation names require an explicit ID. Exports support TXT, Markdown, HTML, JSON and CSV. `--with-media` links native WeCom resource IDs to cached images, files, voice and emotions, with a per-message JSON manifest and a fresh asset directory. Missing, encrypted, ambiguous and unknown media stay explicit. See [local reading and exports](docs/local-reading.md).

Relocated decrypted databases and media caches use `WECOM_DECRYPTED_DIR` and `WECOM_CACHE_DIR`.

For [selective offline export](docs/local-reading.md#choose-pictures-and-videos), use `--media images`, `--media videos` or `--media all`. Add `--single-file` to embed the chosen pictures and playable videos in HTML. Filter by sender, local message ID, dates or per-file size. Use the existing `--with-media` separately for a wider cache export that includes files and voice.

On Windows, `--media images`, `--media all` and `--with-media` include verified pictures from [forwarded chats](docs/local-reading.md#forwarded-pictures-on-windows) up to eight levels deep. HTML shows how many pictures were exported and where an original was unavailable.

## Online Documents And Sheets

```bash
npm install -g @wecom/cli
wecom-cli auth init
wecom-cli auth show --status

$PY -m online.selfcheck
```

Implemented wrappers:

- `online.docs` supports [document search](docs/online-documents.md), normal document creation, reading and Markdown replacement, plus smart-page navigation, reading, creation and import.
- `online.local_docs`: read locally cached/downloaded documents as a fallback when online content APIs are unavailable.
- `online.sheets` supports sheet creation and editing, used ranges, formula and style reads, scoped CSV and workbook version history.
- `online.smartsheets` supports managing child sheets, fields and records, paging through filtered views, selecting columns, sorting and downloading individual file attachments. See [MCP tools](docs/mcp-tools.md).

`wecom-cli 1.1+` introduced a breaking nested command model and added online document, sheet, smart-page, and smart-sheet services. The wrappers detect the installed generation and translate current payloads. Structured legacy smart-page `pages` remain fail-closed because they cannot be mapped losslessly; use Markdown import instead. See [the migration note](docs/wecom-cli-migration.md).

## MCP

Use [local history](docs/history.md) for filtered queries, message context, incremental sync, attachment versions, OCR, voice and semantic search. [Office tools](docs/mcp-tools.md#history-and-office-tools) cover cloud drive, read-only mail, presentation pages, previewed sheet edits, meeting tasks and project tracking.

```bash
bash setup.sh
```

MCP offers local tools such as `wecom_contacts`, `wecom_search` and `wecom_openfile` and local document fallback tools `wecom_local_doc_read_path` and `wecom_local_doc_search`. Online reads include `wecom_doc_search`, `wecom_doc_read`, `wecom_smartpage_read`, `wecom_sheet_get_range` and `wecom_smartsheet_records`. Online write tools require `confirmed=True`.

`setup.sh` creates an isolated `.venv` from the pinned [requirements](requirements.txt). Optional local document parsers are listed in [requirements-documents.txt](requirements-documents.txt).

## Development

```bash
python3 -m pip install -r requirements-dev.txt
python3 -m unittest discover -s tests -v
python3 -m compileall -q server.py online decrypt tests
ruff check online server.py tests
pip-audit -r requirements.txt
npm ci && npm run docs:build -- --output /tmp/wecom-agent-docs --quiet
```

## Structure

```text
decrypt/                          Track B local decrypt/read core
online/                           Track A WecomTeam CLI wrappers
server.py                         MCP thin facade
legacy/self-built-app/            legacy self-built app experiments
docs/                             design notes, status, and development docs
tests/                            unit tests
```

## Safety

- MCP responses can reach the host, logs and cloud models. The default is full access to the tool set. Set `WECOM_MCP_MODE=documents-readonly` or `off` in the server environment and reconnect to limit exposure.
- Keep snapshots, credentials and exports outside version control. Review staged changes even when ignore rules and hooks are active.
- Every online write operation must confirm target, content, and impact before execution.

## Contributors and acknowledgments

Thank you to our [code contributors](https://github.com/freanocank/wecom-agent/graphs/contributors) and everyone who reports issues, suggests improvements, or tests changes. When we merge a community pull request or adopt part of it, we credit the author here, describe their contribution, and link to the original PR.

- [@wdfk-prog](https://github.com/wdfk-prog) added support for exporting images from nested forwarded chats on Windows. They tested the feature with real chat records and confirmed that the exported images matched the cached originals ([PR #4](https://github.com/freanocank/wecom-agent/pull/4)).

## License

MITNC-1.0 covers the maintainer’s original work. Upstream code and third-party contributions received under MIT retain their [original terms](THIRD-PARTY-NOTICES.txt).
