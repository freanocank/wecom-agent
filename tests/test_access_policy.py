"""Authorization tests with mock Windows paths and isolated server imports."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from decrypt.windows import scope
from decrypt.windows import wecom_win as win

ROOT = Path(__file__).resolve().parents[1]


def published(mode):
    code = ("import asyncio,json,server; "
            "print(json.dumps(sorted(t.name for t in asyncio.run(server.mcp.list_tools()))))")
    return json.loads(subprocess.check_output([sys.executable, "-c", code], cwd=ROOT,
                                              env={**os.environ, "WECOM_MCP_MODE": mode}))


class AccessPolicyTests(unittest.TestCase):
    def test_no_implicit_windows_account(self):
        with patch.dict(os.environ, {"WECOM_DATA_DIR": ""}), self.assertRaises(SystemExit):
            win._data_dir()

    def test_ownership_failure_precedes_database_access(self):
        with tempfile.TemporaryDirectory() as root:
            (Path(root) / "message.db").write_bytes(b"fixture")
            with (patch.dict(os.environ, {"WECOM_DATA_DIR": root}),
                  patch.object(win, "require_scope", side_effect=PermissionError("scope denied")),
                  patch.object(win, "read_shared") as reader,
                  patch.object(win, "decrypt_database") as decoder,
                  self.assertRaises(PermissionError)):
                win.decrypt_db("message.db", b"fixture")
            reader.assert_not_called()
            decoder.assert_not_called()

    def test_ambiguous_process_and_traversal_denied(self):
        for path, subject in (("relative", 1), (str(ROOT / ".." / "foreign"), 1), (str(ROOT), 0)):
            with self.subTest(path=path), self.assertRaises(PermissionError):
                scope.require_scope(path, process_id=subject)

    def test_restricted_registration(self):
        for mode in ("off", "typo"):
            self.assertEqual(published(mode), [])
        names = published("documents-readonly")
        self.assertIn("wecom_doc_read", names)
        self.assertIn("wecom_smartsheet_records", names)
        for name in ("wecom_contacts", "wecom_read_chat", "wecom_local_doc_read_path", "wecom_export_chat",
                     "wecom_doc_create", "wecom_smartsheet_download_attachment", "wecom_sheet_update_range"):
            self.assertNotIn(name, names)

    def test_windows_scripts_reject_privilege_and_cross_profile_regressions(self):
        windows = ROOT / "decrypt" / "windows"
        for path in windows.glob("*.ps1"):
            text = path.read_text(encoding="utf-8-sig").casefold()
            for token in ("sedebugprivilege", "adjusttokenprivileges", "c:\\users", "-executionpolicy bypass"):
                self.assertNotIn(token, text, path.name)
        gate = (windows / "scope.ps1").read_text()
        for token in ("GetOwnerSid", "ReturnValue -ne 0", "SessionId -ne", "IsInRole", "ReparsePoint"):
            self.assertIn(token, gate)

    def test_subject_identity_rejects_invalid_ids(self):
        for subject in (None, True, "1", 0, -1):
            with self.subTest(subject=subject), self.assertRaises(PermissionError):
                scope._require_same_subject(subject)
        if os.name == "nt":
            scope._require_same_subject(os.getpid())
            with self.assertRaises(PermissionError):
                scope._require_same_subject(2147483646)
