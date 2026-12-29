"""Join selected evidence locally. Never pass chat or meeting text to an online method."""

from datetime import datetime
from zoneinfo import ZoneInfo

from . import docs, guarded, office


def todo_status(item, now):
    if not item.get("success", True):
        return "unavailable"
    status = item.get("status")
    if status == "finished":
        return "completed"
    if status == "deleted":
        return "deleted"
    if status != "proceed":
        return "unknown"
    due = item.get("deadline") or {}
    try:
        stamp = datetime.fromisoformat(due.get("value") or "")
    except ValueError:
        return "pending"
    if due.get("type") == "date":
        return "overdue" if stamp.date() < now.date() else "pending"
    if not stamp.tzinfo:
        stamp = stamp.replace(tzinfo=now.tzinfo)
    return "overdue" if stamp < now else "pending"


def review(
    start,
    end,
    conversations,
    keyword="",
    docids=None,
    mail_ids=None,
    todo_ids=None,
    meeting_reports=None,
    limit=50,
    cursor="",
    *,
    runner=None,
    local=None,
    now=None,
):
    if not conversations or not start or not end:
        raise ValueError("Specify local chats, start and end dates.")
    if any(len(batch or []) > 20 for batch in (docids, mail_ids, todo_ids, meeting_reports)):
        raise ValueError("Select up to 20 items per source.")
    if local is None:
        import history

        local = history.run
    if now is None:
        try:
            now = datetime.now(ZoneInfo("Asia/Shanghai"))
        except KeyError:
            from datetime import timedelta, timezone

            now = datetime.now(timezone(timedelta(hours=8)))
    result = local(
        action="project",
        start=start,
        end=end,
        conversations=conversations,
        keyword=keyword,
        limit=limit,
        cursor=cursor,
    )
    report = {
        "chat_signals": result,
        "as_of": now.isoformat(),
        "meetings": [],
        "documents": [],
        "mail": [],
        "todos": [],
        "notice": "Dates and keyword filter chat only. Other sources are explicit snapshots. Chat signals and supplied reports require review.",
    }
    for meeting in meeting_reports or []:
        if not meeting.get("meeting_key"):
            raise ValueError("Include the meeting_key with each supplied report.")
        report["meetings"].append(
            {k: meeting.get(k) for k in ("meeting_key", "topic", "decisions", "actions", "open_issues")}
        )
    if todo_ids:
        for item in guarded.track(todo_ids, runner=runner).get("items", []):
            report["todos"].append(dict(item, tracking=todo_status(item, now)))
    if mail_ids:
        for mail in office.mail("get", mail_ids=mail_ids, runner=runner).get("mail_list", []):
            report["mail"].append(
                {k: mail.get(k) for k in ("ori_mail_id", "subject", "sender", "content", "errcode")}
            )
    for docid in docids or []:
        document = office.success(docs.read_document(docid=docid, runner=runner, cli_version="1.3.5"))
        report["documents"].append({"docid": docid, "document": document})
    report["coverage"] = {
        kind: {"requested": len(ids or []), "returned": len(report[kind])}
        for kind, ids in [("todos", todo_ids), ("documents", docids), ("mail", mail_ids)]
    }
    return report
