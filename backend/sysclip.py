"""Windows 系统剪贴板读取（纯本地 Win32 API，不触发浏览器权限弹窗）。"""
from __future__ import annotations

import ctypes
from ctypes import wintypes


def read_clipboard() -> dict:
    """读取 CF_UNICODETEXT 文本；非 Windows 或空剪贴板返回空字符串。"""
    try:
        u32 = ctypes.windll.user32
        k32 = ctypes.windll.kernel32
    except Exception:
        return {"ok": True, "text": ""}

    u32.OpenClipboard.argtypes = [wintypes.HWND]
    u32.OpenClipboard.restype = wintypes.BOOL
    u32.GetClipboardData.argtypes = [wintypes.UINT]
    u32.GetClipboardData.restype = wintypes.HGLOBAL
    u32.CloseClipboard.argtypes = []
    k32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    k32.GlobalLock.restype = wintypes.LPVOID
    k32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    k32.GlobalSize.argtypes = [wintypes.HGLOBAL]
    k32.GlobalSize.restype = ctypes.c_size_t

    CF_UNICODETEXT = 13
    for _ in range(8):
        if u32.OpenClipboard(None):
            break
    else:
        return {"ok": True, "text": ""}
    try:
        h = u32.GetClipboardData(CF_UNICODETEXT)
        if not h:
            return {"ok": True, "text": ""}
        ptr = k32.GlobalLock(h)
        if not ptr:
            return {"ok": True, "text": ""}
        try:
            n = k32.GlobalSize(h) // 2
            raw = ctypes.string_at(ptr, n * 2)
            txt = raw.decode("utf-16-le", errors="ignore").rstrip("\x00")
            return {"ok": True, "text": txt.strip()}
        finally:
            k32.GlobalUnlock(h)
    except Exception:
        return {"ok": True, "text": ""}
    finally:
        u32.CloseClipboard()
