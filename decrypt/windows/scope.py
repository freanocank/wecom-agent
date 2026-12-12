"""Deny foreign or unverified Windows data access. No discovery, privilege or data APIs."""

import os
import stat
import subprocess
from pathlib import Path


def _check_windows_owner(path):
    """Check local file ownership without requiring any PowerShell script to run."""
    try:
        import pywintypes
        import win32api
        import win32con
        import win32file
        import win32security as security
        from win32com.shell import shell, shellcon
    except ImportError as exc:
        raise PermissionError("Windows ownership check requires pywin32") from exc

    try:
        if len(path.drive) != 2 or ":" in str(path)[2:]:
            raise PermissionError("A local drive path is required")
        if win32file.GetDriveType(path.anchor) not in (win32con.DRIVE_FIXED, win32con.DRIVE_REMOVABLE):
            raise PermissionError("Local storage is required")
        profile = Path(shell.SHGetFolderPath(0, shellcon.CSIDL_PROFILE, 0, 0))
        location = Path(win32api.GetLongPathName(str(path)))
        if not profile.is_absolute() or (
            location.is_relative_to(profile.parent) and not location.is_relative_to(profile)
        ):
            raise PermissionError("Windows profile mismatch")
        token = security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
        try:
            caller = security.GetTokenInformation(token, security.TokenUser)[0]
        finally:
            token.Close()
        # Anonymous, LocalSystem, LocalService and NetworkService.
        if security.ConvertSidToStringSid(caller) in {"S-1-5-7", "S-1-5-18", "S-1-5-19", "S-1-5-20"}:
            raise PermissionError("A named Windows user is required")
        descriptor = security.GetFileSecurity(str(path), security.OWNER_SECURITY_INFORMATION)
        if descriptor.GetSecurityDescriptorOwner() != caller:
            raise PermissionError("File owner does not match current Windows user")
    except PermissionError:
        raise
    except (pywintypes.error, OSError) as exc:
        raise PermissionError("Cannot verify local file ownership") from exc


def _require_same_subject(process_id):
    """Deny another session or SID. No client data is requested."""
    if type(process_id) is not int or process_id < 1:
        raise PermissionError("Invalid process identity")
    try:
        import win32api
        import win32com.client
        import win32con
        import win32security as security
        import win32ts

        # A different session can be rejected even when its SID is not visible.
        subject = win32com.client.GetObject("winmgmts:").Get(f"Win32_Process.Handle={process_id}")
        if int(subject.SessionId) != win32ts.ProcessIdToSessionId(os.getpid()):
            raise PermissionError("Windows session mismatch")
        result = subject.ExecMethod_("GetOwnerSid")
        if result.ReturnValue != 0 or not result.Sid:
            raise PermissionError("Cannot verify Windows subject owner")
        token = security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
        try:
            caller = security.GetTokenInformation(token, security.TokenUser)[0]
        finally:
            token.Close()
        if result.Sid != security.ConvertSidToStringSid(caller):
            raise PermissionError("Windows identity mismatch")
    except PermissionError:
        raise
    except Exception as exc:
        raise PermissionError("Cannot verify Windows desktop identity") from exc


def _check_desktop_subject(process_id):
    """Require a normal interactive session before the existing script policy check."""
    try:
        import win32ts
        from win32com.shell import shell

        if win32ts.ProcessIdToSessionId(os.getpid()) <= 0 or shell.IsUserAnAdmin():
            raise PermissionError("An unelevated desktop session is required")
    except PermissionError:
        raise
    except Exception as exc:
        raise PermissionError("Cannot verify Windows desktop session") from exc
    if process_id is not None:
        _require_same_subject(process_id)


def require_scope(path, *, process_id=None, live=False):
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts or str(path).startswith(("//", "\\\\")):
        raise PermissionError("An absolute local path without traversal is required")
    for part in ((*reversed(path.parents), path) if os.name == "nt" else (path,)):
        info = part.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise PermissionError("Links and Windows reparse points are outside the permitted scope")
    if process_id is not None and (type(process_id) is not int or process_id <= 0):
        raise PermissionError("Process identity could not be verified")
    if os.name != "nt":
        if live or process_id is not None:
            raise PermissionError("Windows identity verification is unavailable")
        return
    _check_windows_owner(path)
    if not live and process_id is None:
        return
    _check_desktop_subject(process_id)
    policy = Path(__file__).resolve().with_name("scope.ps1")
    shell = Path(os.environ["SystemRoot"]) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    command = [str(shell), "-NoProfile", "-NonInteractive", "-File", str(policy), "-DataPath", str(path)]
    if live:
        command.append("-Live")
    if process_id is not None:
        command.extend(["-SubjectId", str(process_id)])
    try:
        subprocess.run(command, check=True, timeout=10, capture_output=True)
    except (OSError, subprocess.SubprocessError) as exc:
        raise PermissionError("Windows ownership or session check failed. No access granted.") from exc
