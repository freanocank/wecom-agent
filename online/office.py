"""Bounded wrappers for wecom-cli 1.3.5. No arbitrary method forwarding."""

import os
import shutil
import tempfile
from pathlib import Path

from .wecom_cli import (
    CLI_TEMP_DIR,
    call_json,
    checked_output_file,
    file_response,
    require_confirmation,
)


def success(result):
    if not isinstance(result, dict) or result.get("error") or result.get("errcode"):
        raise ValueError("Unexpected CLI response or rejected operation. Verify the target before retrying.")
    return result


def request(method, payload, runner):
    return success(call_json(method.split(), payload, runner))


def upload_path(path):
    source = Path(path).expanduser()
    if not path or source.is_symlink() or not source.is_file():
        raise ValueError("Select one regular local file.")
    return str(source.resolve())


def _download(method, payload, runner, check=None):
    root = Path(tempfile.mkdtemp(prefix="wecom-download-", dir=CLI_TEMP_DIR)).resolve()
    try:
        data, files = file_response(root, method.split(), payload, runner)
        success(data)
        path = checked_output_file(files, data.get("file_path"))
        if type(data.get("size")) is not int or path.stat().st_size != data["size"]:
            raise ValueError("Download size mismatch.")
        path.chmod(0o600)
        if check:
            check(data["size"])
        return {"file_path": str(path), "size": data["size"]}
    except BaseException:
        shutil.rmtree(root, ignore_errors=True)
        raise


def disk(
    action,
    keywords=None,
    file_id="",
    expected_update_time="",
    folder_id="",
    file_path="",
    limit=20,
    cursor="",
    confirmed=False,
    runner=None,
):
    if action == "search":
        if not keywords or not 1 <= limit <= 100:
            raise ValueError("Set keywords and limit 1..100.")
        payload = {"keywords": keywords, "limit": limit}
        if cursor:
            payload["cursor"] = cursor
        return request("disk files search", payload, runner)
    if action == "upload":
        require_confirmation(confirmed, "disk upload")
        if not folder_id:
            raise ValueError("Specify a target folder_id.")
        source = upload_path(file_path)
        result = request("disk files upload", {"file_path": source, "folder_id": folder_id}, runner)
        fid = result.get("file", {}).get("id")
        if not fid:
            return {"status": "unverified", "result": result}
        saved = disk("get", file_id=fid, runner=runner)
        verified = (
            saved.get("folder_id") == folder_id
            and saved.get("file_size") == os.stat(source).st_size
            and saved.get("file_name") == Path(source).name
        )
        return {"status": "verified" if verified else "unverified", "file": saved}
    if action not in ("get", "download") or not file_id:
        raise ValueError("Use search/upload or get/download with file_id.")

    def metadata():
        info = request("disk files get", {"file_id": file_id}, runner).get("file", {})
        if info.get("id") != file_id:
            raise ValueError("File identity mismatch.")
        return info

    before = metadata()
    if action == "get":
        return before
    if (
        not expected_update_time
        or not before.get("update_time")
        or str(before["update_time"]) != str(expected_update_time)
    ):
        raise ValueError("Missing or changed update_time. Fetch current metadata first.")

    def unchanged(size):
        after = metadata()
        if before.get("file_size") != size or any(
            before.get(k) != after.get(k) for k in ("file_size", "update_time", "file_name")
        ):
            raise ValueError("File changed during download.")

    return dict(_download("disk files download", {"file_id": file_id}, runner, unchanged), file=before)


def mail(
    action,
    keywords=None,
    mail_ids=None,
    media_id="",
    sender="",
    begin_time="",
    end_time="",
    attachments_only=False,
    limit=20,
    cursor="",
    runner=None,
):
    if action == "search":
        if not (keywords or sender or (begin_time and end_time)) or not 1 <= limit <= 100:
            raise ValueError("Specify keywords, sender or date range and limit 1..100.")
        args = {
            "keywords": keywords,
            "sender": sender,
            "begin_time": begin_time,
            "end_time": end_time,
            "has_attachments": attachments_only,
            "limit": limit,
            "cursor": cursor,
        }
        return request("mail search", {k: v for k, v in args.items() if v}, runner)
    if action == "attachment" and media_id:
        return _download("media download", {"media_id": media_id}, runner)
    if action != "get" or not mail_ids or len(mail_ids) > 100:
        raise ValueError("Use search, get with mail_ids or attachment with media_id.")
    root = Path(tempfile.mkdtemp(prefix="wecom-mail-", dir=CLI_TEMP_DIR)).resolve()
    try:
        result, files = file_response(root, ["mail", "get"], {"mail_ids": mail_ids}, runner)
        success(result)
        for item in result.get("mail_list", []):
            if item.get("file_path"):
                path = checked_output_file(files, item["file_path"])
                if path.stat().st_size > 5_000_000:
                    raise ValueError("Mail body exceeds 5 MB.")
                item["content"] = path.read_text(encoding="utf-8")
                del item["file_path"]
        return result
    finally:
        shutil.rmtree(root, ignore_errors=True)


def slides(action, docid="", title="", file_path="", page_index=0, jsx="", confirmed=False, runner=None):
    if action in ("create", "import", "insert"):
        require_confirmation(confirmed, "slide " + action)
    if action == "create" and title.strip():
        return request("doc create", {"doc_type": "ppt", "doc_name": title}, runner)
    if action == "import":
        path = upload_path(file_path)
        if Path(path).suffix.lower() not in (".ppt", ".pptx"):
            raise ValueError("Use a .ppt or .pptx file.")
        return request(
            "doc import", {"doc_type": "ppt", "file_path": path, "file_name": Path(path).name}, runner
        )
    if not docid or action not in ("get", "page", "insert"):
        raise ValueError("Specify docid and get/page/insert, or create with title, or import.")
    meta = request("slide get", {"docid": docid}, runner)
    if action == "get":
        return meta
    count = meta.get("slide_count")
    if type(count) is not int or not 0 <= page_index <= count or (action == "page" and page_index == count):
        raise ValueError("Invalid zero-based page_index.")
    payload = {"docid": docid, "page_index": page_index}
    if action == "page":
        return request("slide pages get", payload, runner)
    if not jsx.strip():
        raise ValueError("Provide the approved JSX for one slide.")
    result = request("slide pages addjsx", dict(payload, jsx_code=jsx), runner)
    if result.get("task_status") in ("processing", "failed"):
        return result
    page = request("slide pages get", payload, runner)
    verified = bool(result.get("slide_id")) and page.get("page_id") == result["slide_id"]
    return {"status": "verified" if verified else "unverified", "result": result, "page": page}
