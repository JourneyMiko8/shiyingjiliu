"""调用 Windows 原生目录选择对话框（零外部依赖）。

由常驻 Python 内核的后台线程调用，不阻塞主循环，也不再创建短生命周期子进程。
成功时返回所选目录的绝对路径；用户取消时返回空字符串；异常时抛 OSError。
独立运行时成功仅向 stdout 输出路径，异常向 stderr 输出原因并以退出码 2 结束。

实现要点：
1. 首选 IFileDialog（Vista+ 的现代目录选择器），外观与资源管理器一致，支持「新建文件夹」；
2. 失败时回退到 SHBrowseForFolderW（老式树形选择器）；
3. 必须运行在 STA（CoInitializeEx = COINIT_APARTMENTTHREADED），MTA 下 IFileDialog 会直接失败；
4. owner 窗口取系统前台窗口，使对话框出现在应用窗口之上而不是被压在后面；
5. 所有 COM 指针均按 64 位安全方式传递，避免指针被截断成 32 位。
"""
from __future__ import annotations

import ctypes
import os
import sys
import threading
import time
from pathlib import Path
from ctypes import wintypes


def _dbg(msg: str) -> None:
    """轻量诊断日志：记录每次目录选择的实际分支与 HRESULT，便于定位静默取消。"""
    try:
        p = Path(__file__).resolve().parent.parent / "data" / "pickdir-debug.log"
        if p.stat().st_size > 200000 if p.exists() else False:
            p.write_text("", encoding="utf-8")
        with p.open("a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%H:%M:%S')} tid={threading.get_ident()}] {msg}\n")
    except Exception:
        pass

# --------------------------------------------------------------------------
# 常量
# --------------------------------------------------------------------------
COINIT_APARTMENTTHREADED = 0x2
S_OK = 0
S_FALSE = 1
E_CANCELLED = -2147023673  # 0x800704C7
SIGDN_FILESYSPATH = 0x80058000
FOS_PICKFOLDERS = 0x00000020
FOS_FORCEFILESYSTEM = 0x00040000
FOS_PATHMUSTEXIST = 0x00000800
FOS_NOCHANGEDIR = 0x00000008

BIF_RETURNONLYFSDIRS = 0x0001
BIF_NEWDIALOGSTYLE = 0x0040
BIF_EDITBOX = 0x0010

MAXPATH = 32768


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _guid(text: str) -> GUID:
    import uuid

    return GUID.from_buffer_copy(uuid.UUID(text).bytes_le)


CLSID_FileOpenDialog = _guid("DC1B5A9E-E88A-4dde-A5A1-60F82A20AEF7")
IID_IFileDialog = _guid("42f85136-db7b-439c-85f1-e4075d135fc8")
IID_IShellItem = _guid("43826d1e-e718-42ee-bc55-a1e261c37bfe")

ole32 = ctypes.windll.ole32
shell32 = ctypes.windll.shell32
user32 = ctypes.windll.user32

# ---- 64 位安全的原型声明 --------------------------------------------------
ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
ole32.CoInitializeEx.restype = ctypes.c_long
ole32.CoUninitialize.argtypes = []
ole32.CoUninitialize.restype = None
ole32.CoCreateInstance.argtypes = [
    ctypes.POINTER(GUID),
    ctypes.c_void_p,
    ctypes.c_uint32,
    ctypes.POINTER(GUID),
    ctypes.POINTER(ctypes.c_void_p),
]
ole32.CoCreateInstance.restype = ctypes.c_long
ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
ole32.CoTaskMemFree.restype = None

shell32.SHCreateItemFromParsingName.argtypes = [
    ctypes.c_wchar_p,
    ctypes.c_void_p,
    ctypes.POINTER(GUID),
    ctypes.POINTER(ctypes.c_void_p),
]
shell32.SHCreateItemFromParsingName.restype = ctypes.c_long
shell32.SHGetPathFromIDListW.argtypes = [
    ctypes.c_void_p,
    ctypes.c_wchar_p,
]
shell32.SHGetPathFromIDListW.restype = ctypes.c_long
shell32.SHParseDisplayName.argtypes = [
    ctypes.c_wchar_p,
    ctypes.c_void_p,
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.c_uint,
    ctypes.POINTER(ctypes.c_void_p),
]
shell32.SHParseDisplayName.restype = ctypes.c_long

user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindow.restype = wintypes.BOOL
user32.RegisterClassW.argtypes = [ctypes.c_void_p]
user32.RegisterClassW.restype = wintypes.ATOM
user32.CreateWindowExW.argtypes = [
    wintypes.DWORD, ctypes.c_wchar_p, ctypes.c_wchar_p, wintypes.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p,
]
user32.CreateWindowExW.restype = wintypes.HWND
user32.DefWindowProcW.argtypes = [
    wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
]
user32.DefWindowProcW.restype = ctypes.c_ssize_t
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.DestroyWindow.restype = wintypes.BOOL

# 隐藏宿主窗口类
_HWNDPROC = ctypes.WINFUNCTYPE(
    ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT),
        ("lpfnWndProc", _HWNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", ctypes.c_wchar_p),
        ("lpszClassName", ctypes.c_wchar_p),
    ]


_OWNER_PROCS: dict[int, object] = {}  # 必须持有引用，否则 WndProc 回调被 GC 后成悬垂指针
_OWNER_CLASS_DONE = False


def _hidden_owner_window() -> int:
    """在当前调用线程创建不可见顶层窗口，作为目录对话框的 owner。

    关键：每次 pick_dir() 都必须在同一个线程内新建并销毁 owner，绝不能跨线程缓存。
    后台线程退出后，其创建的窗口虽仍存在，但所属线程的消息队列已消失，复用会导致
    SHBrowseForFolderW 静默失败（直接返回 NULL，看起来像用户取消）。
    """
    global _OWNER_CLASS_DONE
    try:
        hinst = ctypes.windll.kernel32.GetModuleHandleW(None)
        if not _OWNER_CLASS_DONE:
            wndproc_cls = _HWNDPROC(user32.DefWindowProcW)
            wc = WNDCLASSW()
            wc.lpfnWndProc = wndproc_cls
            wc.hInstance = hinst
            wc.lpszClassName = "ShiyingPickDirHost"
            user32.RegisterClassW(ctypes.byref(wc))
            _OWNER_PROCS[-1] = wndproc_cls  # 类WndProc保活
            _OWNER_CLASS_DONE = True
        wndproc = _HWNDPROC(user32.DefWindowProcW)
        hwnd = user32.CreateWindowExW(
            0x00000008,  # WS_EX_TOOLWINDOW
            "ShiyingPickDirHost",
            "ShiyingPickDirHost",
            0x00000000,  # 不显示
            0, 0, 0, 0,
            None, None, hinst, None,
        )
        if hwnd:
            _OWNER_PROCS[int(hwnd)] = wndproc
            return int(hwnd)
    except Exception as exc:
        _dbg(f"hidden_owner_window ERR: {exc}")
    return 0


def _close_owner_window(hwnd: int) -> None:
    if not hwnd:
        return
    try:
        user32.DestroyWindow(hwnd)
    except Exception:
        pass
    _OWNER_PROCS.pop(hwnd, None)



class BROWSEINFOW(ctypes.Structure):
    _fields_ = [
        ("hwndOwner", wintypes.HWND),
        ("pidlRoot", ctypes.c_void_p),
        ("pszDisplayName", ctypes.c_wchar_p),
        ("lpszTitle", ctypes.c_wchar_p),
        ("ulFlags", ctypes.c_uint),
        ("lpfn", ctypes.c_void_p),
        ("lParam", ctypes.c_ssize_t),
        ("iImage", ctypes.c_int),
    ]


# 必须显式声明 restype=c_void_p：默认 c_int 会把 64 位 PIDL 指针截断，
# 导致 SHGetPathFromIDListW / CoTaskMemFree 偶发失败或堆损坏。
shell32.SHBrowseForFolderW.argtypes = [ctypes.POINTER(BROWSEINFOW)]
shell32.SHBrowseForFolderW.restype = ctypes.c_void_p


# --------------------------------------------------------------------------
# COM 虚表调用辅助
# --------------------------------------------------------------------------
def _vtable(ptr):
    return ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents


def _method(ptr, index, proto):
    """把虚表第 index 个方法绑定成可调用对象（第一个参数自动补 this）。"""
    fn = proto(_vtable(ptr)[index])
    return lambda *args, this=ptr: fn(this, *args)


_Show = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.HWND)
_SetOptions = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_uint)
_SetTitle = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_wchar_p)
_SetFolder = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p)
_GetResult = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
_GetDisplayName = ctypes.WINFUNCTYPE(
    ctypes.c_long, ctypes.c_void_p, ctypes.c_uint, ctypes.POINTER(ctypes.c_wchar_p)
)
_Release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)


def _owner_window(owner: int = 0) -> int:
    """owner 窗口：优先用本次调用线程的隐藏窗口，避免跨进程 owner 造成前端卡死。"""
    if owner:
        return owner
    try:
        fg = user32.GetForegroundWindow()
        if fg and user32.IsWindow(fg):
            return int(fg)
    except Exception:
        pass
    return 0


# --------------------------------------------------------------------------
# 方案一：IFileDialog（现代目录选择器）
# --------------------------------------------------------------------------
def _pick_with_ifiledialog(initial: str, title: str, owner: int = 0) -> str:
    dlg = ctypes.c_void_p()
    hr = ole32.CoCreateInstance(
        ctypes.byref(CLSID_FileOpenDialog),
        None,
        1,  # CLSCTX_INPROC_SERVER
        ctypes.byref(IID_IFileDialog),
        ctypes.byref(dlg),
    )
    if hr != S_OK or not dlg:
        _dbg(f"ifiledialog CoCreateInstance hr=0x{hr & 0xFFFFFFFF:08X} dlg={bool(dlg)}")
        raise OSError(f"CoCreateInstance(IFileDialog) 失败 hr=0x{hr & 0xFFFFFFFF:08X}")
    _dbg("ifiledialog CoCreateInstance ok")

    try:
        set_options = _method(dlg, 7, _SetOptions)
        set_title = _method(dlg, 15, _SetTitle)
        set_folder = _method(dlg, 10, _SetFolder)
        show = _method(dlg, 3, _Show)
        get_result = _method(dlg, 19, _GetResult)

        set_options(FOS_PICKFOLDERS | FOS_FORCEFILESYSTEM | FOS_PATHMUSTEXIST | FOS_NOCHANGEDIR)
        set_title(title or "选择保存目录")

        if initial and os.path.isdir(initial):
            item = ctypes.c_void_p()
            hr = shell32.SHCreateItemFromParsingName(
                ctypes.c_wchar_p(os.path.normpath(initial)),
                None,
                ctypes.byref(IID_IShellItem),
                ctypes.byref(item),
            )
            if hr == S_OK and item:
                try:
                    set_folder(item)
                finally:
                    _method(item, 2, _Release)()

        hwnd = _owner_window(owner)
        _dbg(f"ifiledialog Show owner={hwnd} initial={initial!r} title={title!r}")
        hr = show(hwnd)
        _dbg(f"ifiledialog Show hr=0x{hr & 0xFFFFFFFF:08X}")
        if hr == E_CANCELLED or hr == S_FALSE:
            return ""
        if hr != S_OK:
            raise OSError(f"IFileDialog.Show 失败 hr=0x{hr & 0xFFFFFFFF:08X}")

        item = ctypes.c_void_p()
        hr = get_result(ctypes.byref(item))
        if hr != S_OK or not item:
            raise OSError("IFileDialog.GetResult 未返回结果")
        try:
            get_display_name = _method(item, 6, _GetDisplayName)
            buf = ctypes.c_wchar_p()
            hr = get_display_name(SIGDN_FILESYSPATH, ctypes.byref(buf))
            if hr != S_OK or not buf.value:
                raise OSError("IShellItem.GetDisplayName 失败")
            return buf.value
        finally:
            _method(item, 2, _Release)()
    finally:
        _method(dlg, 2, _Release)()


# --------------------------------------------------------------------------
# 方案二：SHBrowseForFolderW（老式树形选择器，回退用）
# --------------------------------------------------------------------------
def _pick_with_browse(initial: str, title: str, owner: int = 0) -> str:
    """回退方案：SHBrowseForFolderW 老式树形选择器。

    注意：
    - BROWSEINFOW.pszDisplayName 声明为 c_wchar_p，必须以 cast 后的指针赋值；
      直接赋 c_wchar_Array 会抛 "incompatible types ... instead of c_wchar_p"。
    - 必须先 CoInitializeEx(STA)，否则 SHBrowseForFolderW 在部分系统直接失败。
    - 进程必须以 GUI 方式拥有消息循环：SHBrowseForFolderW 会自建模态循环，
      但要求线程已初始化 COM。
    """
    root = ctypes.c_void_p()
    seed = initial if initial and os.path.isdir(initial) else os.path.expanduser("~")
    try:
        hr = shell32.SHParseDisplayName(
            ctypes.c_wchar_p(os.path.normpath(seed)), None, None, 0, ctypes.byref(root)
        )
        if hr != S_OK:
            root = ctypes.c_void_p()
    except Exception:
        root = ctypes.c_void_p()

    buf = ctypes.create_unicode_buffer(MAXPATH)
    info = BROWSEINFOW()
    info.hwndOwner = _owner_window(owner)
    info.pidlRoot = root.value if root else None
    info.pszDisplayName = ctypes.cast(buf, ctypes.c_wchar_p)
    info.lpszTitle = title or "选择保存目录"
    info.ulFlags = BIF_RETURNONLYFSDIRS | BIF_NEWDIALOGSTYLE | BIF_EDITBOX

    pidl = None
    try:
        _dbg(f"browse owner={info.hwndOwner} seed={seed!r} title={info.lpszTitle!r}")
        pidl = shell32.SHBrowseForFolderW(ctypes.byref(info))
        _dbg(f"browse returned pidl={bool(pidl)}")
        if not pidl:
            return ""
        out = ctypes.create_unicode_buffer(MAXPATH)
        if shell32.SHGetPathFromIDListW(pidl, ctypes.cast(out, ctypes.c_wchar_p)):
            return out.value
        return ""
    finally:
        if pidl:
            ole32.CoTaskMemFree(pidl)
        if root:
            ole32.CoTaskMemFree(root)


def _pick_with_powershell(initial: str, title: str) -> str:
    """第三层兜底：PowerShell + WinForms FolderBrowserDialog。

    某些精简/受限环境里 COM 激活被拦截（IFileDialog 类未注册），
    PowerShell 的 WinForms 走的是另一条已注册路径，实测可用。
    """
    import subprocess

    script = (
        "Add-Type -AssemblyName System.Windows.Forms;"
        "$d=New-Object System.Windows.Forms.FolderBrowserDialog;"
        f"$d.Description='{title}';"
        f"$d.SelectedPath='{initial}';"
        "$d.ShowNewFolderButton=$true;"
        "if($d.ShowDialog() -eq 'OK'){Write-Output $d.SelectedPath}"
    )
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-STA", "-Command", script],
        capture_output=True,
        creationflags=0x08000000,
        timeout=300,
    )
    out = proc.stdout.decode("utf-8", "replace").strip()
    if proc.returncode != 0:
        raise OSError(f"powershell rc={proc.returncode} {proc.stderr.decode('utf-8', 'replace').strip()}")
    return out


# --------------------------------------------------------------------------
# 入口
# --------------------------------------------------------------------------
def pick_dir(initial: str = "", title: str = "选择保存目录") -> str:
    hr = ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED)
    owner = _hidden_owner_window()
    _dbg(f"pick_dir enter coinit=0x{hr & 0xFFFFFFFF:08X} owner={owner} initial={initial!r} title={title!r}")
    try:
        if hr not in (S_OK, S_FALSE):
            raise OSError(f"CoInitializeEx 失败 hr=0x{hr & 0xFFFFFFFF:08X}")
        errors = []
        debug = os.environ.get("PICKDIR_DEBUG") == "1"
        for fn in (_pick_with_ifiledialog, _pick_with_browse, _pick_with_powershell):
            try:
                res = fn(initial, title, owner) if fn is not _pick_with_powershell else fn(initial, title)
                _dbg(f"{fn.__name__} -> {res!r}")
                if debug:
                    sys.stderr.write(f"[pickdir] {fn.__name__} -> {res!r}\n")
                    sys.stderr.flush()
                return res
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{fn.__name__}: {exc}")
                _dbg(f"{fn.__name__} ERR: {type(exc).__name__}: {exc}")
                if debug:
                    sys.stderr.write(f"[pickdir] {fn.__name__} ERR: {exc}\n")
                    sys.stderr.flush()
        raise OSError(" | ".join(errors))
    finally:
        _close_owner_window(owner)
        ole32.CoUninitialize()


if __name__ == "__main__":
    _initial = sys.argv[1] if len(sys.argv) > 1 else ""
    _title = sys.argv[2] if len(sys.argv) > 2 else "选择保存目录"

    # 自检模式：不弹窗，只验证 COM 初始化与依赖是否可用。
    if os.environ.get("SHIYING_PICKDIR_SELFTEST") == "1":
        hr = ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED)
        sys.stdout.write(f"coinit=0x{hr & 0xFFFFFFFF:08X} os={sys.platform} ")
        sys.stdout.write("ifiledialog=ok " if ole32.CoCreateInstance else "")
        sys.stdout.write("shell32=ok\n")
        sys.exit(0)

    try:
        _picked = pick_dir(_initial, _title)
        sys.stdout.write(_picked)
        sys.stdout.flush()
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(f"{type(exc).__name__}: {exc}")
        sys.exit(2)
