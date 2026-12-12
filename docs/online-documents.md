---
title: Online Documents
description: Search WeCom documents, navigate smart pages, read content and manage documents.
---

# Online Documents

The `online.docs` module supports the legacy CLI `0.1.x` and the current `1.1+` nested command model. On current releases, check `method_help` for `doc search`, `doc contents get` and `smartpage pages get`. Structured legacy smart-page payloads remain available only on `0.1.x`.

## Authenticate and inspect support

```bash
npm install -g @wecom/cli
wecom-cli auth init
wecom-cli auth show --status
python3 -m online.selfcheck
```

An authenticated session can still lack an API category. Treat an enterprise permission error as a capability boundary instead of retrying the same command.

## Find an online document

Use `wecom_doc_search` in MCP or `search_documents` in Python. Each call requests one page of results accessible to the caller. The service may omit `docs` when there are no matches.

```python
from online.docs import search_documents

query = dict(keywords=["LQA weekly", "LQA 周报"], doc_types=["doc", "smartpage"],
             search_scope="title", sort_by="modify_time", limit=10)
matches = search_documents(**query)
for item in matches.get("docs", []):
    print(item["doc_type"], item["doc_name"], item["docid"])
if matches.get("has_more") and matches.get("next_cursor"):
    next_page = search_documents(**query, cursor=matches["next_cursor"])
```

- Pass up to 20 alternative terms or phrases. Use `keywords=[]` only with a type, user or time filter. The wrapper rejects an unfiltered empty search.
- Choose `title`, `content` or the default `title_content`. Sort by `best_match`, `create_time` or `modify_time`. The page size is 1 to 100.
- `doc_types` accepts `doc`, `sheet`, `smartsheet`, `smartpage`, `collect`, `ppt`, `mind`, `flow`, `journal` and `pdf`. Search coverage extends beyond the types whose bodies the wrappers can read.
- Supply up to 50 IDs per list in `creator_userids` and `visitor_userids`. The fields `created_after`, `created_before`, `opened_after` and `opened_before` use `YYYY-MM-DD HH:MM:SS`.

Check the returned document type, title, creator and URL before choosing a result. Consult the [official search guide](https://github.com/WecomTeam/wecom-cli/blob/main/skills/wecomcli-doc-manage/SKILL.md) for filter semantics.

## Read a smart page

Use `wecom_smartpage_read` in MCP or `read_smartpage` in Python. Supply the document ID or its editable or published WeCom smart-page URL. First inspect the outline, then select a page using its actual `page_id`. The flat list uses `parent_id` to indicate hierarchy.

```python
from online.docs import read_smartpage

tree = read_smartpage(docid="SMARTPAGE_ID")
for page in tree.get("pages", []):
    print(page["page_id"], page.get("parent_id"), page.get("page_title"))
body = read_smartpage(docid="SMARTPAGE_ID", page_id="PAGE_ID_FROM_OUTLINE")
```

The default is Markdown. The CLI 1.3.5 request schema also lists `text`, `block` and `xml`. For [large pages](https://github.com/WecomTeam/wecom-cli/blob/main/skills/wecomcli-smartpage/references/smartpage-edit.md) the CLI can save content to disk. The wrapper checks that the file belongs to the current request, returns its UTF-8 text in `content_file_inner`, drops the temporary path and cleans up the directory. Follow embedded links separately to read [smart sheets](/smart-sheets).

## Create a normal document

```python
from online.docs import create_document

created = create_document("Release Checklist", confirmed=True)
```

`create_document()` sends legacy `doc create_doc` or current `doc create`, both with document type `3`.

## Read latest document content

```python
from online.docs import read_document

latest = read_document(docid="DOC_ID", content_type="markdown")
```

This requires `wecom-cli 1.1+` and calls `doc contents get`. Legacy `0.1.x` raises a compatibility error before making a request.

## Replace document content

Target a document by either `docid` or `url`, never both:

```python
from online.docs import write_document_markdown

updated = write_document_markdown(
    docid="DOC_ID",
    content="# Release Checklist\n\n- Verify build\n- Publish notes",
    confirmed=True,
)
```

The wrapper sends legacy `doc edit_doc_content` or current `doc contents overwrite`. This is a replacement operation, so confirm the full resulting body before execution.

## Create a smart page

```python
from online.docs import create_smartpage

result = create_smartpage(
    "Project Hub",
    pages=[],
    confirmed=True,
)
```

On CLI `1.1+`, `pages` must be empty because the current create API only accepts a title. A non-empty structured legacy payload is rejected before execution.

Import an existing Markdown file when the page needs initial content:

```python
from online.docs import import_smartpage_markdown

result = import_smartpage_markdown(
    "Project Hub",
    "/path/to/project-hub.md",
    confirmed=True,
)
```

## Local document fallback

Use `online.local_docs` when current online reads are unavailable because of a legacy CLI, permissions, or an offline workflow. It can inspect files already cached, downloaded, or opened on the current device:

```python
from online.local_docs import read_path, search

one = read_path("~/Downloads/Release Checklist.docx")
matches = search("Release Checklist", max_results=5)
```

Every result identifies itself as `local-cache-fallback` and records that the file may be stale relative to the online document. A missing match means the file was not found in the searched local roots; it does not prove that the online document does not exist.

## Default search roots

When `WECOM_LOCAL_DOC_ROOTS` is unset, the fallback checks the WeCom cache when available and then the user's Downloads, Documents, and Desktop directories. Set custom roots with the platform path separator:

```bash
export WECOM_LOCAL_DOC_ROOTS="$HOME/WorkDocs:$HOME/Downloads"
```
