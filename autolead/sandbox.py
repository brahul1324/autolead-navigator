"""Check that the browser's page processes really are sandboxed.

Asking for a sandbox is not proof of getting one, so this asks Windows what each
page ("renderer") process is allowed to do. A sandboxed renderer runs below the
level of ordinary programs; an unsandboxed one runs at the same level as them.
"""

import sys

from playwright.sync_api import Browser
from playwright.sync_api import Error as PlaywrightError

# Windows "integrity levels": untrusted 0x0000, low 0x1000, normal programs 0x2000.
LOW_INTEGRITY = 0x1000


def integrity_level(pid: int) -> int | None:
    """The integrity level of a Windows process, or None if it cannot be read."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    advapi.OpenProcessToken.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi.GetTokenInformation.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD)]
    advapi.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
    advapi.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
    advapi.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)
    advapi.GetSidSubAuthority.argtypes = [ctypes.c_void_p, wintypes.DWORD]

    query_limited, token_query, integrity_class = 0x1000, 0x0008, 25
    process = kernel.OpenProcess(query_limited, False, pid)
    if not process:
        return None
    token = wintypes.HANDLE()
    try:
        if not advapi.OpenProcessToken(process, token_query, ctypes.byref(token)):
            return None
        size = wintypes.DWORD()
        advapi.GetTokenInformation(token, integrity_class, None, 0, ctypes.byref(size))
        data = ctypes.create_string_buffer(size.value)
        if not advapi.GetTokenInformation(token, integrity_class, data, size, ctypes.byref(size)):
            return None
        sid = ctypes.c_void_p.from_buffer(data).value  # first member of the structure
        last = advapi.GetSidSubAuthorityCount(sid).contents.value - 1
        return advapi.GetSidSubAuthority(sid, last).contents.value
    finally:
        if token:
            kernel.CloseHandle(token)
        kernel.CloseHandle(process)


def renderer_levels(browser: Browser) -> list[int | None]:
    """The integrity level of every page process the browser is running."""
    try:
        session = browser.new_browser_cdp_session()
        try:
            processes = session.send("SystemInfo.getProcessInfo")["processInfo"]
        finally:
            session.detach()
    except PlaywrightError:
        return []
    return [integrity_level(p["id"]) for p in processes if p["type"] == "renderer"]


def sandbox_verified(browser: Browser) -> bool:
    """True only with positive proof. "Could not check" counts as no."""
    levels = renderer_levels(browser)
    return bool(levels) and all(level is not None and level <= LOW_INTEGRITY for level in levels)
