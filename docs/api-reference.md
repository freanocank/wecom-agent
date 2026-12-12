---
title: Python API Reference
description: Public helpers for WecomTeam CLI calls, documents, standard sheets, smart sheets, and local document access.
---

# Python API Reference

The public modules expose small functions that are directly testable with injected runners. Online writes require `confirmed=True`; read-only metadata calls do not.

## Local queries and transcript exports

```python
from contextlib import closing
from decrypt.local_io import connect_readonly
from decrypt.local_query import MessageStore
from decrypt.transcript_export import export_chat

with closing(connect_readonly("/path/to/Info.db")) as conn:
    store = MessageStore(conn)  # platform="windows" for message_table schemas
    conversations = store.conversation_page(limit=100, offset=0)
    messages = store.search("keyword", days=7, limit=50, offset=0)
    chat = store.read_chat("conversation-id", days=7, limit=50)
    result = export_chat(
        store, "/path/to/Info.db", "conversation-id", "export/chat.html",
        with_media=True, cache_root="/path/to/Caches",
    )
```

The query result includes full message bodies, stable message/conversation IDs and pagination totals. Invalid windows and ambiguous conversation names raise `ValueError` before export. `export_chat` writes a private local transcript and optionally a media sidecar with relative files in a fresh asset directory. Unknown or missing media stays explicit; no remote downloads occur. The platform CLIs supply native user/conversation name maps and Windows single-chat name resolution.

`decrypt.wxwork_crypto.decrypt_database(db_path, out_path, raw_key, reader=None)` consumes a validated committed main/WAL snapshot, decrypts wxSQLite3 AES-128 pages and checks ordinary SQLite tables before atomic publication. `reader` is keyword-only and supports the Windows shared file reader. A plain SQLite input may pass `raw_key=None`. Failures leave the existing output intact. See [local reading](/local-reading) for the no-HMAC integrity boundary.

## CLI foundation

### `WecomCliError`

```python
class WecomCliError(RuntimeError)
```

Raised when a `wecom-cli` subprocess exits with a nonzero status. The instance retains `argv`, `returncode`, `stdout`, and `stderr`.

### `WecomCliCompatibilityError`

```python
class WecomCliCompatibilityError(RuntimeError)
```

Raised before execution when a legacy wrapper payload cannot be translated safely to CLI `1.1+`.

### `run_json`

```python
run_json(args, payload=None, timeout=60, cli="wecom-cli", run=subprocess.run)
```

Runs a CLI command, serializes an optional payload after `--json`, and parses JSON stdout. Empty stdout returns `{}`; non-JSON stdout is returned as text.

### `run_text`

```python
run_text(args, timeout=30, cli="wecom-cli", run=subprocess.run)
```

Runs a CLI command and returns stripped text stdout. Raises `WecomCliError` on a nonzero exit.

### `require_confirmation`

```python
require_confirmation(confirmed, action)
```

Raises `PermissionError` when `confirmed` is false. Every wrapped online write calls this function before invoking the CLI.

### `target_payload`

```python
target_payload(docid=None, url=None)
```

Returns either `{"docid": ...}` or `{"url": ...}`. Exactly one argument must be present; otherwise the function raises `ValueError`.

### `current_target_payload`

```python
current_target_payload(docid=None, url=None)
```

Returns a current-generation `{"docid": ...}` payload. A supported WeCom document URL is validated and converted to its document ID.

### `cli_generation`

```python
cli_generation(value)
```

Parses a semantic version string and returns `legacy` for versions below `1.1.0` or `current` otherwise. Unparseable values raise `ValueError`.

### `doc_call`

```python
doc_call(command, payload=None, runner=None)
```

Dispatches `wecom-cli doc <command>` through `run_json` or an injected runner.

### `auth_status`

```python
auth_status(runner=None, cli_version=None)
```

Uses legacy `--auth-status` or current `--status` according to the detected version.

### `version`

```python
version(runner=None)
```

Returns the installed `wecom-cli --version` output.

### `doc_command_supported`

```python
doc_command_supported(command, runner=None)
```

Checks a document command with `--schema`. Returns `False` when the command raises `WecomCliError` and `True` otherwise.

## Normal documents

### `create_document`

```python
create_document(name, confirmed=False, runner=None, cli_version=None)
```

Creates a normal document through legacy `doc create_doc` or current `doc create`.

### `search_documents`

```python
search_documents(
    keywords, *, search_scope="title_content", doc_types=None,
    creator_userids=None, visitor_userids=None, created_after=None, created_before=None,
    opened_after=None, opened_before=None, sort_by="best_match", limit=10,
    cursor=None, runner=None, cli_version=None,
)
```

Returns one page from `doc search`. Supply up to 20 keyword alternatives or an empty list with a filter. See [document search and pagination](/online-documents) for accepted values.

### `read_smartpage`

```python
read_smartpage(docid=None, url=None, page_id=None, content_type="markdown", runner=None, cli_version=None)
```

Reads the outline or one selected page through `smartpage pages get`. Choose one of `docid` and `url`. A large single-page response is returned inline under `content_file_inner` after checking the file path. Both document search and smart-page reading require a current CLI with the corresponding method.

### `read_document`

```python
read_document(
    docid=None,
    url=None,
    content_type="markdown",
    runner=None,
    cli_version=None,
)
```

Reads the latest normal-document body through current `doc contents get`. Legacy CLIs raise `WecomCliCompatibilityError` before execution.

### `write_document_markdown`

```python
write_document_markdown(
    docid=None,
    url=None,
    content="",
    confirmed=False,
    runner=None,
    cli_version=None,
)
```

Replaces a normal document body through legacy `doc edit_doc_content` or current `doc contents overwrite`.

### `create_smartpage`

```python
create_smartpage(title, pages=None, confirmed=False, auto_file=False, runner=None, cli_version=None)
```

Creates a smart page. On CLI `1.1+`, `pages` must be empty and the wrapper calls `smartpage create`; a non-empty legacy structure fails closed.

### `import_smartpage_markdown`

```python
import_smartpage_markdown(title, file_path, confirmed=False, runner=None, cli_version=None)
```

Imports a local Markdown file through `smartpage import`. Requires CLI `1.1+`.

## Local document fallback

### `read_path`

```python
read_path(path, limit=8000)
```

Reads one local file and returns a structured result with source, freshness, path, file metadata, status, and either text content or a visual marker.

### `search`

```python
search(keyword, roots=None, max_results=5, limit=8000)
```

Finds matching local filenames, reads the newest matches, and labels the result as a potentially stale local-cache fallback. An empty keyword raises `ValueError`.

### `find_files`

```python
find_files(keyword, roots=None, max_results=5)
```

Returns supported local paths whose names contain the case-insensitive keyword, sorted by modification time descending.

### `default_roots`

```python
default_roots()
```

Returns roots from `WECOM_LOCAL_DOC_ROOTS` when configured. Otherwise it includes the available WeCom file cache and the user's Downloads, Documents, and Desktop directories.

## Standard online sheets

### `create_sheet`

```python
create_sheet(name, confirmed=False, runner=None, cli_version=None)
```

Creates an online sheet through legacy `doc create_doc` or current `sheet create`.

### `get_info`

```python
get_info(docid=None, url=None, runner=None, cli_version=None)
```

Reads standard sheet metadata and subsheet structure with legacy `sheet_get_info` or current `sheet get`.

### `get_range`

```python
get_range(
    docid=None,
    url=None,
    sheet_id="",
    cell_range="",
    mode="default",
    runner=None,
    cli_version=None,
)
```

Reads current online sheet cells through `sheet ranges get`. CLI `1.1+`, a sheet ID and an explicit A1 range are required for both structured and CSV modes.

### Workbook, cells and version history

```python
get_workbook(docid=None, url=None, runner=None, cli_version=None)
get_cells(sheet_id, cell_range, docid=None, url=None, include=None, csv=False, runner=None, cli_version=None)
get_version(docid=None, url=None, runner=None, cli_version=None)
list_versions(docid=None, url=None, limit=20, cursor=None, runner=None, cli_version=None)
```

These helpers call the discovered `sheet workbook get`, `sheet cells get` and read-only `sheet version` methods. See [online sheets](/online-sheets) for response and pagination details.

### `add_subsheet`

```python
add_subsheet(
    docid=None,
    url=None,
    title="",
    row_count=100,
    column_count=20,
    index=None,
    confirmed=False,
    runner=None,
    cli_version=None,
)
```

Adds a child sheet with an explicit title and dimensions. The optional index controls its position.

### `delete_subsheet`

```python
delete_subsheet(docid=None, url=None, sheet_id="", confirmed=False, runner=None, cli_version=None)
```

Deletes the specified child sheet with `sheet_delete_sub`.

### `append_row`

```python
append_row(
    docid=None,
    url=None,
    sheet_id="",
    values=None,
    confirmed=False,
    runner=None,
    cli_version=None,
)
```

Converts a sequence with `row_data()` and appends it through `sheet_append_data`.

### `update_range`

```python
update_range(
    docid=None,
    url=None,
    sheet_id="",
    start_row=0,
    start_column=0,
    rows=None,
    confirmed=False,
    runner=None,
    cli_version=None,
)
```

Writes a two-dimensional matrix beginning at the supplied zero-based row and column.

### `row_data`

```python
row_data(values, generation="legacy")
```

Returns an existing `{"values": ...}` row unchanged or converts a sequence into a WeCom row payload.

### `cell_data`

```python
cell_data(value, generation="legacy")
```

Converts Python numbers, text, `None`, links, formulas, and explicitly typed dictionaries into WeCom cell payloads. Unsupported typed dictionaries raise `ValueError`.

## Smart sheets

Every function in this section accepts an optional `cli_version`. The module detects the installed generation and routes to legacy flat document commands or the current nested `smartsheet` service.

### `create_smartsheet`

```python
create_smartsheet(name, confirmed=False, runner=None)
```

Creates a smart-sheet document through legacy `create_doc` with document type `10` or current `smartsheet create`.

### `get_sheets`

```python
get_sheets(docid=None, url=None, runner=None)
```

Returns child-sheet metadata through legacy `smartsheet_get_sheet` or current `smartsheet sheets list`.

### `add_sheet`

```python
add_sheet(docid=None, url=None, title=None, confirmed=False, runner=None)
```

Adds a child sheet. Current CLI requires a non-empty title.

### `update_sheet`

```python
update_sheet(
    docid=None,
    url=None,
    sheet_id="",
    title="",
    confirmed=False,
    runner=None,
)
```

Renames a child sheet by translating the ID and title to the installed generation's payload.

### `delete_sheet`

```python
delete_sheet(docid=None, url=None, sheet_id="", confirmed=False, runner=None)
```

Deletes a smart-sheet child sheet.

### `get_fields`

```python
get_fields(docid=None, url=None, sheet_id="", runner=None)
```

Returns field metadata through legacy `smartsheet_get_fields` or current `smartsheet fields list`.

### `add_fields`

```python
add_fields(
    docid=None,
    url=None,
    sheet_id="",
    fields=None,
    confirmed=False,
    runner=None,
)
```

Adds the supplied field payloads to a child sheet.

### `update_fields`

```python
update_fields(
    docid=None,
    url=None,
    sheet_id="",
    fields=None,
    confirmed=False,
    runner=None,
)
```

Updates the supplied field payloads for a child sheet.

### `delete_fields`

```python
delete_fields(
    docid=None,
    url=None,
    sheet_id="",
    field_ids=None,
    confirmed=False,
    runner=None,
)
```

Deletes the listed field IDs from a child sheet.

### `add_records`

```python
add_records(
    docid=None,
    url=None,
    sheet_id="",
    records=None,
    confirmed=False,
    auto_file=False,
    runner=None,
)
```

Adds records. `auto_file=True` selects the legacy extension and is rejected on current CLI releases.

### `update_records`

```python
update_records(
    docid=None,
    url=None,
    sheet_id="",
    records=None,
    key_type=None,
    confirmed=False,
    auto_file=False,
    runner=None,
)
```

Updates known records and optionally sends `key_type`. Short legacy values `FIELD_TITLE` and `FIELD_ID` are normalized for current CLI releases. `auto_file=True` remains legacy-only.

### `delete_records`

```python
delete_records(
    docid=None,
    url=None,
    sheet_id="",
    record_ids=None,
    confirmed=False,
    runner=None,
)
```

Deletes the listed known record IDs.

### `get_records`

```python
get_records(
    docid=None,
    url=None,
    sheet_id="",
    limit=100,
    cursor=None,
    start=None,
    key_type=None,
    field_ids=None,
    field_titles=None,
    view_id=None,
    filter_spec=None,
    sort=None,
    runner=None,
    cli_version=None,
)
```

Reads one page of smart-sheet records through CLI `1.1+`. Legacy CLI releases raise `WecomCliCompatibilityError` before execution.

### Views and individual file downloads

```python
get_views(docid=None, url=None, sheet_id="", limit=100, cursor=None, runner=None, cli_version=None)
download_attachment(file_url, runner=None, cli_version=None)
```

Use the selected view's ID with `get_records`. Pass the exact `fileUrl` of one requested file-column attachment to obtain a checked temporary `file_path` and `size` in bytes. See [smart sheets](/smart-sheets).

## Local file utilities

### `read_file`

```python
read_file(path, limit=8000)
```

Reads supported text, workbook, Word, PDF, and image paths. It returns diagnostic text for missing paths or unavailable optional parsers and returns a visual marker for image-only content.

### `copy_unique`

```python
copy_unique(src, dst_dir)
```

Copies a media file into a destination directory without overwriting an existing same-name file.

## Testability

Online helpers accept an optional `runner`. Unit tests use this seam to inspect the exact command and payload without contacting WeCom. Run the repository suite with:

```bash
python3 -m unittest discover -s tests
```
