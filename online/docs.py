"""Online document helpers backed by legacy and current wecom-cli commands."""

from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlparse

from .wecom_cli import (
    CLI_TEMP_DIR,
    WecomCliCompatibilityError,
    call_json,
    checked_output_file,
    current_target_payload,
    doc_call,
    file_response,
    require_confirmation,
    resolve_generation,
    target_payload,
)

DOC_TYPES = {"doc", "sheet", "smartsheet", "smartpage", "collect", "ppt", "mind", "flow", "journal", "pdf"}


def _search_list(name, values, maximum):
    if not isinstance(values, list) or len(values) > maximum or not all(
        isinstance(v, str) and v.strip() for v in values
    ):
        raise ValueError(f"{name} must be an array of up to {maximum} non-blank strings.")


def search_documents(
    keywords, *, search_scope="title_content", doc_types=None, creator_userids=None, visitor_userids=None,
    created_after=None, created_before=None, opened_after=None, opened_before=None,
    sort_by="best_match", limit=10, cursor=None, runner=None, cli_version=None,
):
    """Return one page of visible matches. Keywords are literal alternatives."""
    _search_list("keywords", keywords, 20)
    if search_scope not in ("title", "title_content", "content"):
        raise ValueError("search_scope must be title, title_content or content.")
    if sort_by not in ("best_match", "create_time", "modify_time"):
        raise ValueError("sort_by must be best_match, create_time or modify_time.")
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("limit must be an integer from 1 to 100.")
    filters = {}
    for key, values, maximum in (
        ("doc_types", doc_types, 10), ("creator_userids", creator_userids, 50), ("visitor_userids", visitor_userids, 50),
    ):
        if values is not None:
            _search_list(key, values, maximum)
            if key == "doc_types" and not DOC_TYPES.issuperset(values):
                raise ValueError("Unknown doc_types value.")
            if values:
                filters[key] = values
    for prefix, after, before in (("created", created_after, created_before), ("opened", opened_after, opened_before)):
        for suffix, value in (("after", after), ("before", before)):
            if value is not None:
                if not isinstance(value, str) or len(value) != 19 or datetime.fromisoformat(value).isoformat(" ") != value:
                    raise ValueError(f"{prefix}_{suffix} must use YYYY-MM-DD HH:MM:SS.")
                filters[f"{prefix}_{suffix}"] = value
        if after and before and after >= before:
            raise ValueError(f"{prefix}_after must be earlier than {prefix}_before.")
    if not keywords and not filters:
        raise ValueError("Supply keywords or a document type, user or time filter.")
    if resolve_generation(cli_version=cli_version, runner=runner) != "current":
        raise WecomCliCompatibilityError("doc search requires wecom-cli 1.1+.")
    payload = {"keywords": keywords, "search_scope": search_scope, "sort_by": sort_by, "limit": limit, **filters}
    if cursor:
        payload["cursor"] = cursor
    return call_json(["doc", "search"], payload, runner=runner)


def read_smartpage(docid=None, url=None, page_id=None, content_type="markdown", runner=None, cli_version=None):
    """Read the page tree or one selected page, inlining file-backed content."""
    payload = current_target_payload(docid=docid, url=url)
    if url and not urlparse(url).path.startswith("/smartpage/"):
        raise ValueError("Expected an editable or published WeCom /smartpage/ link.")
    if not payload["docid"].strip() or (page_id is not None and not page_id.strip()):
        raise ValueError("Document and page IDs cannot be blank.")
    if content_type not in ("markdown", "text", "block", "xml"):
        raise ValueError("content_type must be markdown, text, block or xml.")
    if resolve_generation(cli_version=cli_version, runner=runner) != "current":
        raise WecomCliCompatibilityError("smartpage pages get requires wecom-cli 1.1+.")
    args = ["smartpage", "pages", "get"]
    payload["content_type"] = content_type
    if page_id is None:
        return call_json(args, payload, runner=runner)
    payload["page_id"] = page_id
    with TemporaryDirectory(prefix="wecom-page-", dir=CLI_TEMP_DIR) as temp:
        response, files = file_response(Path(temp).resolve(), args, payload, runner)
        if not isinstance(response, dict):
            raise WecomCliCompatibilityError("Expected a JSON object from smartpage pages get.")
        data = response.get("data") if isinstance(response.get("data"), dict) else response
        pages = data.get("pages") or []
        if not isinstance(pages, list) or len(pages) > 1:
            raise ValueError("Expected at most one selected smart page.")
        for page in pages:
            if not isinstance(page, dict) or page.get("page_id", page_id) != page_id:
                raise ValueError("Unexpected page returned by smartpage pages get.")
            if page.get("file_path"):
                saved = checked_output_file(files, page["file_path"])
                page["content_file_inner"] = saved.read_bytes().decode("utf-8")
                del page["file_path"]
        return response


def create_document(name, confirmed=False, runner=None, cli_version=None):
    require_confirmation(confirmed, "create_document")
    if resolve_generation(cli_version=cli_version, runner=runner) == "current":
        return call_json(
            ["doc", "create"],
            {"doc_name": name, "doc_type": 3},
            runner=runner,
        )
    return doc_call("create_doc", {"doc_name": name, "doc_type": 3}, runner=runner)


def read_document(docid=None, url=None, content_type="markdown", runner=None, cli_version=None):
    if resolve_generation(cli_version=cli_version, runner=runner) != "current":
        raise WecomCliCompatibilityError("doc contents get requires wecom-cli 1.1+.")
    payload = current_target_payload(docid=docid, url=url)
    payload["content_type"] = content_type
    return call_json(["doc", "contents", "get"], payload, runner=runner)


def write_document_markdown(
    docid=None,
    url=None,
    content="",
    confirmed=False,
    runner=None,
    cli_version=None,
):
    require_confirmation(confirmed, "write_document_markdown")
    if resolve_generation(cli_version=cli_version, runner=runner) == "current":
        payload = current_target_payload(docid=docid, url=url)
        payload.update({"content": content, "content_type": "markdown"})
        return call_json(["doc", "contents", "overwrite"], payload, runner=runner)
    payload = target_payload(docid=docid, url=url)
    payload.update({"content": content, "content_type": 1})
    return doc_call("edit_doc_content", payload, runner=runner)


def create_smartpage(
    title,
    pages=None,
    confirmed=False,
    auto_file=False,
    runner=None,
    cli_version=None,
):
    require_confirmation(confirmed, "create_smartpage")
    if resolve_generation(cli_version=cli_version, runner=runner) == "current":
        if pages:
            raise WecomCliCompatibilityError(
                "Structured smartpage pages cannot be translated safely to wecom-cli 1.1+; "
                "use import_smartpage_markdown with a Markdown file."
            )
        if auto_file:
            raise WecomCliCompatibilityError("auto_file is only available with the legacy smartpage extension.")
        return call_json(["smartpage", "create"], {"name": title}, runner=runner)
    command = "+smartpage_create" if auto_file else "smartpage_create"
    return doc_call(command, {"title": title, "pages": pages or []}, runner=runner)


def import_smartpage_markdown(
    title,
    file_path,
    confirmed=False,
    runner=None,
    cli_version=None,
):
    require_confirmation(confirmed, "import_smartpage_markdown")
    if resolve_generation(cli_version=cli_version, runner=runner) != "current":
        raise WecomCliCompatibilityError("smartpage import requires wecom-cli 1.1+.")
    if not file_path:
        raise ValueError("file_path is required.")
    return call_json(
        ["smartpage", "import"],
        {"name": title, "file_path": str(file_path)},
        runner=runner,
    )
