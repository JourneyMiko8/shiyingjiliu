"""在 Windows 桌面创建/更新「拾影 · 集流」快捷方式（零外部依赖）。

使用原生 IShellLinkW + IPersistFile COM 接口，图标指向应用内最新 shiying.ico，
并触发 SHChangeNotify 刷新 Explorer 图标缓存。成功仅输出 JSON。
"""
from __future__ import annotations

import ctypes
import json
import os
import sys
import uuid
from ctypes import wintypes
from pathlib import Path


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _guid(text: str) -> GUID:
    return GUID.from_buffer_copy(uuid.UUID(text).bytes_le)


CLSID_ShellLink = _guid("00021401-0000-0000-C000-000000000046")
IID_IShellLinkW = _guid("000214F9-0000-0000-C000-000000000046")
IID_IPersistFile = _guid("0000010b-0000-0000-C000-000000000046")

ole32 = ctypes.WinDLL('ole32', use_last_error=True)  # 独立 DLL 实例，避免与 pickdir 共享 argtypes
ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
ole32.CoInitializeEx.restype = ctypes.c_long
# 用 c_void_p 传 GUID 指针：同一进程内多个模块各自定义同名 GUID 时，
# 避免 ctypes 按类名缓存 LP_GUID 导致「expected LP_GUID instance」类型冲突。
ole32.CoCreateInstance.argtypes = [
    ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
    ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
]
ole32.CoCreateInstance.restype = ctypes.c_long

_Release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)
_QueryInterface = ctypes.WINFUNCTYPE(
    ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
)
_SetPath = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_wchar_p)
_SetDescription = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_wchar_p)
_SetWorkingDirectory = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_wchar_p)
_SetIconLocation = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int)
_SetShowCmd = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.WORD)
_Save = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_wchar_p, wintypes.BOOL)


def _method(ptr, index, proto):
    vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return proto(vtbl[index])


def _vt_call(ptr, index, proto, *args):
    vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    fn = proto(vtbl[index])
    return fn(ptr, *args)


def desktop_dir() -> Path:
    """取真实桌面路径（兼容 OneDrive 重定向）。"""
    buf = ctypes.create_unicode_buffer(1024)
    if ctypes.windll.shell32.SHGetFolderPathW(None, 0, None, 0, buf) == 0 and buf.value:
        return Path(buf.value)
    return Path(os.path.expanduser("~")) / "Desktop"


def make_shortcut(exe: str, ico: str, name: str = "拾影 · 集流") -> dict:
    exe = os.path.abspath(exe)
    if not os.path.isfile(exe):
        return {"ok": False, "error": f"找不到程序：{exe}"}
    ico = os.path.abspath(ico) if ico and os.path.isfile(ico) else ""
    dest = desktop_dir() / f"{name}.lnk"

    ole32.CoInitializeEx(None, 2)  # STA
    link = ctypes.c_void_p()
    try:
        hr = ole32.CoCreateInstance(
            ctypes.byref(CLSID_ShellLink), None, 1, ctypes.byref(IID_IShellLinkW), ctypes.byref(link)
        )
        if hr != 0 or not link:
            raise OSError(f"CoCreateInstance(ShellLink) 失败 0x{hr & 0xFFFFFFFF:08X}")
        _vt_call(link, 20, _SetPath, exe)
        _vt_call(link, 7, _SetDescription, "拾影 · 集流 —— 本地视频下载与文案工作台")
        _vt_call(link, 9, _SetWorkingDirectory, os.path.dirname(exe))
        if ico:
            _vt_call(link, 17, _SetIconLocation, ico, 0)
        # SW_SHOWMINNOACTIVE(7)：以「最小化且不抢焦点」启动。
        # 主程序为 console subsystem（受限宿主实测 GUI subsystem 会连累 ffmpeg 被拦截），
        # Explorer 默认会为其弹出一个控制台窗口（用户看到「启动闪黑窗」）；
        # 最小化启动 + 运行时 hook 立即 FreeConsole，控制台在任务栏短暂存在、
        # 桌面上不再出现黑色窗口。
        _vt_call(link, 15, _SetShowCmd, 7)

        persist = ctypes.c_void_p()
        hr = _vt_call(link, 0, _QueryInterface, ctypes.byref(IID_IPersistFile), ctypes.byref(persist))
        if hr != 0 or not persist:
            raise OSError(f"QueryInterface(IPersistFile) 失败 0x{hr & 0xFFFFFFFF:08X}")
        try:
            hr = _vt_call(persist, 6, _Save, str(dest), True)
            if hr != 0:
                raise OSError(f"保存快捷方式失败 0x{hr & 0xFFFFFFFF:08X}")
        finally:
            _vt_call(persist, 2, _Release)
    finally:
        if link:
            _vt_call(link, 2, _Release)
        ole32.CoUninitialize()

    # 刷新 Explorer 图标缓存
    try:
        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0x0000, None, None)
    except Exception:
        pass
    return {"ok": True, "lnk": str(dest), "target": exe, "icon": ico}


if __name__ == "__main__":
    try:
        root = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path(__file__).resolve().parents[1]
        exe = str(root / "拾影集流.exe")
        ico = str(root / "public" / "icons" / "shiying.ico")
        print(json.dumps(make_shortcut(exe, ico), ensure_ascii=False))
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        sys.exit(2)
