---
title: Smart Sheets
description: Manage smart-sheet containers, fields, and records through confirmed WecomTeam CLI operations.
---

# Smart Sheets

`online.smartsheets` routes operations across the legacy CLI `0.1.x` flat document commands and the current CLI `1.1+` nested `smartsheet` service.

Run `python3 -m online.selfcheck` before using this module. The report shows the detected generation and read/write wrapper coverage.

## Create and inspect

```python
from online.smartsheets import create_smartsheet, get_fields, get_sheets

created = create_smartsheet("Localization Tracker", confirmed=True)
sheets = get_sheets(docid="DOC_ID")
fields = get_fields(docid="DOC_ID", sheet_id="SHEET_ID")
```

`get_sheets()` and `get_fields()` are read-only. Legacy create uses document type `10`; current create uses `smartsheet create`.

## Manage child sheets

```python
from online.smartsheets import add_sheet, delete_sheet, update_sheet

added = add_sheet(docid="DOC_ID", title="Backlog", confirmed=True)
renamed = update_sheet(
    docid="DOC_ID",
    sheet_id="SHEET_ID",
    title="Ready",
    confirmed=True,
)
removed = delete_sheet(
    docid="DOC_ID",
    sheet_id="SHEET_ID",
    confirmed=True,
)
```

## Manage fields

Field payloads are passed to the CLI without inventing a schema. Build them from the installed command's schema output:

```bash
wecom-cli smartsheet fields add --schema
```

```python
from online.smartsheets import add_fields, delete_fields, update_fields

add_fields(
    docid="DOC_ID",
    sheet_id="SHEET_ID",
    fields=[{"field_title": "Status", "field_type": "TEXT"}],
    confirmed=True,
)

update_fields(
    docid="DOC_ID",
    sheet_id="SHEET_ID",
    fields=[{"field_id": "FIELD_ID", "field_title": "Workflow Status"}],
    confirmed=True,
)

delete_fields(
    docid="DOC_ID",
    sheet_id="SHEET_ID",
    field_ids=["FIELD_ID"],
    confirmed=True,
)
```

## Read and manage records

Record reads require CLI `1.1+`:

```python
from online.smartsheets import get_records

page = get_records(
    docid="DOC_ID",
    sheet_id="SHEET_ID",
    limit=100,
    key_type="field_title",
)
```

Use the returned cursor for the next page. Legacy CLI `0.1.x` does not expose record reads and raises a compatibility error.

### Read one view and its attachments

```python
from online.smartsheets import get_views, get_records, download_attachment

target = {"docid": "DOC_ID", "sheet_id": "SHEET_ID"}
views = get_views(**target)
page = get_records(
    **target, view_id="VIEW_ID", field_titles=["Status", "Evidence"], limit=20,
    filter_spec={"conjunction": "and", "conditions": [{
        "field_title": "Status", "field_type": "single_select", "operator": "is",
        "string_value": {"value": ["Ready"]},
    }]},
    sort=[{"field_title": "Status", "desc": False}],
)
# After selecting the requested record and its attachment field:
# saved = download_attachment(attachment["fileUrl"])
```

Use a returned view ID and field names or field IDs. Keep the same options for subsequent pages. `cursor` takes precedence over `start`. Limit each page to 1–1000 rows and fewer than 10,000 cells. If you omit the field selection, check the field count before choosing the limit.

For a requested file, take the exact `fileUrl` from the selected record's `attachment` value. If only the filename is visible, use `records list` for that record. Pass the HTTPS URL or opaque `*ss*` reference as data. Do not guess URLs, upload files, or use image fields. The wrapper asks the official CLI to save one file in a fresh private temporary directory and checks its path and byte count. Copy the returned file to the intended local destination for long-term use. An error or an incomplete response leaves no accepted file.

See the official [record read guide](https://github.com/WecomTeam/wecom-cli/blob/main/skills/wecomcli-smartsheet/references/smart-sheet-read.md) and [attachment guide](https://github.com/WecomTeam/wecom-cli/blob/main/skills/wecomcli-smartsheet/references/smart-sheet-file-download.md).

### Write records

```python
from online.smartsheets import add_records, delete_records, update_records

add_records(
    docid="DOC_ID",
    sheet_id="SHEET_ID",
    records=[{"values": {"Status": "Ready"}}],
    confirmed=True,
)

update_records(
    docid="DOC_ID",
    sheet_id="SHEET_ID",
    records=[{"record_id": "RECORD_ID", "values": {"Status": "Done"}}],
    key_type="FIELD_TITLE",
    confirmed=True,
)

delete_records(
    docid="DOC_ID",
    sheet_id="SHEET_ID",
    record_ids=["RECORD_ID"],
    confirmed=True,
)
```

`auto_file=True` is only supported by the legacy `+smartsheet_*_auto_file` extension. Current CLI calls reject this flag instead of silently ignoring it.
