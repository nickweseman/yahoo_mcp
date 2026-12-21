"""Win32 Credential Manager reader and single-instance mutex for windowless pythonw.exe runs."""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from pathlib import Path

CRED_TYPE_GENERIC = 1
WAIT_OBJECT_0 = 0x00000000
WAIT_ABANDONED = 0x00000080
PROCESS_TERMINATE = 0x0001
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SYNCHRONIZE = 0x00100000


class _FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


class _CREDENTIALW(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR),
        ("Comment", wintypes.LPWSTR),
        ("LastWritten", _FILETIME),
        ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
        ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wintypes.LPWSTR),
        ("UserName", wintypes.LPWSTR),
    ]


def read_generic_credential_secret(target_name: str) -> str | None:
    """Read a Generic Credential password from Windows Credential Manager (UTF-16LE)."""
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi32.CredReadW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.POINTER(_CREDENTIALW)),
    ]
    advapi32.CredReadW.restype = wintypes.BOOL
    advapi32.CredFree.argtypes = [ctypes.c_void_p]
    advapi32.CredFree.restype = None

    cred_ptr = ctypes.POINTER(_CREDENTIALW)()
    if not advapi32.CredReadW(target_name, CRED_TYPE_GENERIC, 0, ctypes.byref(cred_ptr)):
        return None
    try:
        cred = cred_ptr.contents
        size = int(cred.CredentialBlobSize)
        if not cred.CredentialBlob or size <= 0:
            return ""
        raw = bytes(cred.CredentialBlob[:size])
        return raw.decode("utf-16-le")
    finally:
        advapi32.CredFree(cred_ptr)


def acquire_single_instance_mutex(name: str, wait_ms: int = 5000) -> int | None:
    """Acquire a named Windows mutex, waiting up to wait_ms for a stopping instance to release it.

    Returns the mutex handle if acquired, or None if another live instance still holds it.
    """
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    handle = kernel32.CreateMutexW(None, False, name)
    if not handle:
        return None
    result = kernel32.WaitForSingleObject(handle, wintypes.DWORD(wait_ms))
    if result in (WAIT_OBJECT_0, WAIT_ABANDONED):
        return int(handle)
    kernel32.CloseHandle(handle)
    return None


def release_mutex(handle: int | None) -> None:
    if not handle:
        return
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.ReleaseMutex.argtypes = [wintypes.HANDLE]
    kernel32.ReleaseMutex.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.ReleaseMutex(wintypes.HANDLE(handle))
    kernel32.CloseHandle(wintypes.HANDLE(handle))


def terminate_previous_instance(pid_file: Path, wait_ms: int = 5000) -> bool:
    """Terminate a previous python/pythonw server instance recorded in pid_file.

    Needed on Windows because `.venv\\Scripts\\pythonw.exe` is a launcher stub that spawns
    the base `pythonw.exe` as a child; Task Scheduler StopExisting only kills the stub.
    Verifies the target PID's image name is python.exe or pythonw.exe before terminating.
    """
    if not pid_file.is_file():
        return False
    try:
        old_pid = int(pid_file.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return False
    if old_pid <= 0 or old_pid == os.getpid():
        return False

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.TerminateProcess.restype = wintypes.BOOL
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    access = PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_TERMINATE | SYNCHRONIZE
    proc = kernel32.OpenProcess(access, False, wintypes.DWORD(old_pid))
    if not proc:
        return False
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buf))
        if not kernel32.QueryFullProcessImageNameW(proc, 0, buf, ctypes.byref(size)):
            return False
        exe_name = Path(buf.value).name.lower()
        if exe_name not in ("python.exe", "pythonw.exe"):
            return False
        if not kernel32.TerminateProcess(proc, 0):
            return False
        kernel32.WaitForSingleObject(proc, wintypes.DWORD(wait_ms))
        return True
    finally:
        kernel32.CloseHandle(proc)


def write_pid_file(pid_file: Path) -> None:
    pid_file.parent.mkdir(parents=True, exist_ok=True)
    tmp = pid_file.with_suffix(".tmp")
    tmp.write_text(f"{os.getpid()}\n", encoding="utf-8")
    os.replace(tmp, pid_file)
