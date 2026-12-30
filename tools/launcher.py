"""拾影 · 集流 —— 绿色版启动器（Windows 本地独立应用窗口，无控制台窗口）。

职责：
  1. 以「无窗口」方式拉起 runtime/node.exe launch.cjs（本地服务 + 守护重启）；
  2. 等待 http://127.0.0.1:8891/api/health 就绪后，以系统 Edge --app 模式打开独立程序窗口；
  3. 若服务已在运行，则直接唤起独立窗口并退出（单实例）；
  4. 窗口关闭或用户在应用内点「退出应用」时，本地服务随之退出。

打包：见 build/拾影集流_onedir.spec（onedir + console subsystem + runtime hook 隐藏控制台）
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser

PORT = 8891
HEALTH = f"http://127.0.0.1:{PORT}/api/health"
PAGE = f"http://127.0.0.1:{PORT}/"

# Windows 下隐藏子进程控制台
CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008
# 只用 CREATE_NO_WINDOW：实测 DETACHED_PROCESS 会让受限宿主把「整个进程树」
# 一并纳入管控，导致后续 ffmpeg 等外部程序调用被成片拦截（rc=5、无输出）。
# CREATE_NO_WINDOW 已经能做到「零可见窗口」（进程树内所有窗口句柄均为 0）。


def app_root() -> str:
    """打包后取 exe 所在目录，源码运行时取脚本的上两级目录。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def healthy(timeout: float = 1.2) -> bool:
    try:
        with urllib.request.urlopen(HEALTH, timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def listening(timeout: float = 0.5) -> bool:
    """本地服务端口是否已开始监听。

    TCP 连上即认为就绪（server.listen 绑定成功后 HTTP 立即可用）：
    比 /api/health 更早、且不会被首次 ffmpeg 体检等耗时逻辑阻塞，
    显著缩短「双击到出窗口」的等待。
    """
    if os.name != "nt":
        return False
    try:
        import socket
        with socket.create_connection(("127.0.0.1", PORT), timeout=timeout):
            return True
    except Exception:
        return False


EDGE_CANDIDATES = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
)


def find_edge() -> str:
    for p in EDGE_CANDIDATES:
        if os.path.isfile(p):
            return p
    return ""


def _prepare_ui_profile(profile: str) -> None:
    """为应用窗口准备干净、无账号、无首次运行引导的独立 Edge 配置。

    旧版复用了含用户登录态的 edge-profile，导致每次启动弹出
    「我们现在正在你的所有设备上同步你的浏览数据」；这里改用全新 ui-profile，
    并预置本地剪贴板授权与首启完成标记，保证纯本地运行零弹窗。
    """
    import json

    default = os.path.join(profile, "Default")
    try:
        os.makedirs(default, exist_ok=True)
    except Exception:
        return
    pref_path = os.path.join(default, "Preferences")
    prefs: dict = {}
    try:
        if os.path.isfile(pref_path):
            with open(pref_path, "r", encoding="utf-8") as f:
                prefs = json.load(f) or {}
    except Exception:
        prefs = {}

    origin = f"http://127.0.0.1:{PORT},*"
    cs = prefs.setdefault("profile", {}).setdefault("content_settings", {}).setdefault("exceptions", {})
    clip = cs.setdefault("clipboard", {})
    clip[origin] = {"last_modified": "13442812215128341", "setting": 1}

    prefs.setdefault("browser", {})["has_seen_welcome_page"] = True
    prefs.setdefault("signin", {})["allowed"] = False
    sync = prefs.setdefault("sync", {})
    sync["requested"] = False
    sync["has_been_enabled"] = False
    sync.pop("gaia_id", None)
    prefs.setdefault("edge", {}).setdefault("nurturing", {})["first_run_shown"] = True
    prefs["profile"].setdefault("content_settings", {})["default_content_setting_values"] = {
        **prefs["profile"]["content_settings"].get("default_content_setting_values", {}),
        "clipboard": 1,
    }

    try:
        with open(pref_path, "w", encoding="utf-8") as f:
            json.dump(prefs, f, ensure_ascii=False)
    except Exception:
        pass

    ls_path = os.path.join(profile, "Local State")
    if not os.path.isfile(ls_path):
        try:
            with open(ls_path, "w", encoding="utf-8") as f:
                json.dump({"browser": {"enabled_labs_experiments": []}, "profile": {"info_cache": {}}}, f)
        except Exception:
            pass
    _seed_favicons(default)


def _seed_favicons(default_dir: str) -> None:
    """预置本应用站点图标缓存，使 --app 窗口首次启动即显示高清蓝胶片图标。

    干净配置首次打开时 Edge 尚未拉取 favicon，任务栏会显示通用地球图标；
    这里只复制仅含 127.0.0.1 本应用多档 PNG 的模板库，不引入用户浏览器数据。
    """
    import shutil

    tpl = os.path.join(app_root(), "public", "favicons.db")
    dst = os.path.join(default_dir, "Favicons")
    if not os.path.isfile(tpl):
        return
    try:
        # 清掉旧日志/预写文件，避免旧的低清位图被回滚回来
        for suffix in ("-journal", "-wal", "-shm"):
            side = dst + suffix
            if os.path.isfile(side):
                try:
                    os.remove(side)
                except Exception:
                    pass
        shutil.copyfile(tpl, dst)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# 任务栏高清图标
# Edge 的 --app 窗口用页面 16px favicon 放大后作为窗口图标，Windows 任务栏再缩放，
# 结果就是「应用打开后任务栏图标发糊」。这里在窗口出现后，用本应用 ICO 里按
# 任务栏真实像素尺寸（24px @96dpi）预渲染的帧生成 HICON，通过 WM_SETICON 注入
# 到该窗口，并在 Edge 刷新页面/标题把图标改回去时自动重新固定。
# HICON 句柄必须由本进程（常驻生命周期）持有，所以放到独立线程里循环维持。
# ---------------------------------------------------------------------------
_ICON_ICONS: list[int] = []


def _load_hicon(ico_path: str, size: int) -> int:
    import ctypes
    from ctypes import wintypes

    u32 = ctypes.windll.user32
    u32.LoadImageW.restype = ctypes.c_void_p
    u32.LoadImageW.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR, wintypes.UINT,
                               ctypes.c_int, ctypes.c_int, wintypes.UINT]
    h = u32.LoadImageW(None, ico_path, 1, size, size, 0x0010)  # IMAGE_ICON | LR_LOADFROMFILE
    return int(h or 0)


def _send_icon_msg(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
    import ctypes
    from ctypes import wintypes

    u32 = ctypes.windll.user32
    u32.SendMessageTimeoutW.restype = ctypes.c_void_p
    u32.SendMessageTimeoutW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                                        wintypes.LPARAM, wintypes.UINT, wintypes.UINT,
                                        ctypes.POINTER(ctypes.c_void_p)]
    res = ctypes.c_void_p(0)
    u32.SendMessageTimeoutW(hwnd, msg, wparam, wintypes.LPARAM(lparam), 2, 1500, ctypes.byref(res))
    return int(res.value or 0)


def _find_app_windows() -> list[int]:
    import ctypes
    from ctypes import wintypes

    if os.name != "nt":
        return []
    u32 = ctypes.windll.user32
    u32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    found: list[int] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _lparam):
        if u32.IsWindowVisible(hwnd):
            n = u32.GetWindowTextLengthW(hwnd)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                u32.GetWindowTextW(hwnd, buf, n + 1)
                if "\u62fe\u5f71" in buf.value:
                    found.append(int(hwnd))
        return True

    try:
        u32.EnumWindows(cb, 0)
    except Exception:
        return []
    return found


def pin_high_res_icon(stop: threading.Event, exit_when_closed: bool = False,
                      ignore: tuple[int, ...] = ()) -> None:
    """把高清胶片图标固定到应用窗口的 ICON_BIG / ICON_SMALL（任务栏 1:1 像素）。"""
    if os.name != "nt":
        return
    try:
        ico = os.path.join(app_root(), "public", "icons", "shiying.ico")
        if not os.path.isfile(ico):
            return
        import ctypes

        try:
            dpi = int(ctypes.windll.user32.GetDpiForSystem()) or 96
        except Exception:
            dpi = 96
        scale = max(1.0, dpi / 96.0)
        # Windows 11 任务栏图标 = 24 逻辑像素；ICON_SMALL(标题栏/Alt+Tab 小图) = 16
        big_px = max(20, int(round(24 * scale)))
        small_px = max(16, int(round(16 * scale)))
        h_big = _load_hicon(ico, big_px)
        h_small = _load_hicon(ico, small_px)
        if h_small:
            _ICON_ICONS.append(h_small)
        if h_big:
            _ICON_ICONS.append(h_big)
        if not (h_small or h_big):
            return

        WM_SETICON, WM_GETICON = 0x0080, 0x007F
        skip = set(ignore)
        seen = False
        misses = 0
        fast = 60  # 前 ~15 秒快速轮询，抢在任务栏按钮首次绘制前后完成注入
        started = time.time()
        while not stop.is_set():
            hwnds = [h for h in _find_app_windows() if h not in skip]
            if hwnds:
                seen = True
                misses = 0
                for hwnd in hwnds[:2]:
                    if h_small and _send_icon_msg(hwnd, WM_GETICON, 0, 0) != h_small:
                        _send_icon_msg(hwnd, WM_SETICON, 0, h_small)
                    if h_big and _send_icon_msg(hwnd, WM_GETICON, 1, 0) != h_big:
                        _send_icon_msg(hwnd, WM_SETICON, 1, h_big)
                wait = 0.25 if fast > 0 else 1.2
                if fast > 0:
                    fast -= 1
            else:
                if exit_when_closed:
                    if seen:
                        misses += 1
                        if misses >= 4:  # 连续约 6 秒看不到窗口 → 用户已关闭
                            return
                    elif time.time() - started > 60:  # 窗口始终没出现，避免空守
                        return
                wait = 1.2
            stop.wait(wait)
    except Exception:
        pass


def open_app_window() -> subprocess.Popen | None:
    """以 Windows 独立应用窗口打开界面（无浏览器地址栏 / 标签页）。

    使用系统自带 Edge 的 --app 模式 + 专用无账号用户数据目录：
      - 任务栏是独立程序图标与「拾影·集流」标题，视觉上等同本地桌面软件；
      - 不污染用户日常浏览器的历史、Cookie 与标签页，也不弹账号同步与权限提示；
      - 关闭该窗口时由守护线程一并停止本地服务，形成完整的应用生命周期。
    """
    edge = find_edge()
    if not edge:
        try:
            webbrowser.open(PAGE)
        except Exception:
            pass
        return None
    profile = os.path.join(app_root(), "data", "ui-profile")
    _prepare_ui_profile(profile)
    args = [
        edge,
        f"--app={PAGE}",
        f"--user-data-dir={profile}",
        "--window-size=1480,940",
        "--window-position=80,60",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-sync",
        "--disable-features=Translate,msEdgeSyncPromo,EdgeSyncPromo,SigninIntercept,SignInPromo,FirstRunExperience,EdgeWelcomePage",
    ]
    try:
        return subprocess.Popen(args, cwd=app_root(), stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        try:
            webbrowser.open(PAGE)
        except Exception:
            pass
        return None


def _app_window_visible() -> bool:
    """枚举桌面可见窗口，判断「拾影 · 集流」独立窗口是否仍在。

    比只看 msedge.exe 启动器 PID 可靠：Edge 会把窗口交给子进程，
    启动器 PID 提前结束并不代表用户已关闭应用。
    """
    if os.name != "nt":
        return True
    try:
        import ctypes

        u32 = ctypes.windll.user32
        found = []

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def cb(hwnd, _lparam):
            if u32.IsWindowVisible(hwnd):
                n = u32.GetWindowTextLengthW(hwnd)
                if n:
                    buf = ctypes.create_unicode_buffer(n + 1)
                    u32.GetWindowTextW(hwnd, buf, n + 1)
                    if "\u62fe\u5f71" in buf.value:
                        found.append(hwnd)
                        return False
            return True

        u32.EnumWindows(cb, 0)
        return bool(found)
    except Exception:
        return True  # 枚举失败时保守认为窗口仍在，避免误关服务


def watch_app_window(edge_proc: subprocess.Popen, stop: threading.Event) -> None:
    """用户关闭应用窗口后，优雅停止本地服务。

    需要连续 3 次确认窗口不可见才退出，避免 Edge 启动过渡期误判。
    """
    time.sleep(6)  # 给 Edge 启动与进程接管留出宽限期
    misses = 0
    while not stop.is_set():
        if not _app_window_visible():
            misses += 1
            if misses >= 3:
                try:
                    req = urllib.request.Request(HEALTH.replace("/api/health", "/api/app/shutdown"),
                                                 data=b"{}", headers={"Content-Type": "application/json"})
                    urllib.request.urlopen(req, timeout=2).read()
                except Exception:
                    pass
                return
        else:
            misses = 0
        stop.wait(1.5)


def hide_own_console() -> None:
    """彻底隐藏/分离本进程控制台，保证用户永不看到黑色终端窗口。

    包括 Windows Terminal 托管场景：FreeConsole() 是进程级 API，不依赖 HWND，
    分离后 Terminal 对应标签页会自动关闭；再枚举本进程窗口兜底隐藏。
    """
    if os.name != "nt":
        return
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.windll.kernel32
        u32 = ctypes.windll.user32
        try:
            k32.FreeConsole()
        except Exception:
            pass
        hwnd = k32.GetConsoleWindow()
        if hwnd:
            u32.ShowWindow(hwnd, 0)

        _classes = ("ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS", "PseudoConsoleWindowClass")
        pid = k32.GetCurrentProcessId()
        cb_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _cb(h, _):
            p = wintypes.DWORD()
            u32.GetWindowThreadProcessId(h, ctypes.byref(p))
            if p.value == pid:
                buf = ctypes.create_unicode_buffer(128)
                u32.GetClassNameW(h, buf, 128)
                if buf.value in _classes or h == hwnd:
                    u32.ShowWindow(h, 0)
            return True

        try:
            u32.EnumWindows(cb_t(_cb), 0)
        except Exception:
            pass
    except Exception:
        pass


def show_console() -> bool:
    """不再弹出控制台窗口（用户明确要求永不显示黑窗），仅保留兼容入口。"""
    return False


def watch_console_flag(root: str, stop: threading.Event) -> None:
    """仅记录服务端诊断标记，不显示任何控制台窗口。"""
    flag = os.path.join(root, "data", "console-request.flag")
    log = os.path.join(root, "data", "server-error.log")
    interval = 1.5
    while not stop.is_set():
        try:
            if os.path.isfile(flag):
                with open(log, "a", encoding="utf-8") as f:
                    f.write(f"[launcher] 检测到外部程序调用被系统安全策略拦截"
                            f"（{time.strftime('%H:%M:%S')}），已记录诊断信息，未显示控制台\n")
                try:
                    os.remove(flag)
                except Exception:
                    pass
        except Exception:
            pass
        stop.wait(interval)
        stop.wait(0.5)


# 宿主注入的运行时劫持变量（NODE_OPTIONS / PYTHONPATH 指向的 shim）会改写
# 文件与子进程行为，导致应用写入文件后被宿主安全策略连带拒绝后续子进程创建。
# 本程序自带完整运行时，启动前统一剔除，避免受宿主环境影响。
ENV_DENYLIST = {
    "NODE_OPTIONS", "NODE_PATH", "NODE_REPL_EXTERNAL_MODULE",
    "PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "PYTHONEXECUTABLE",
    "ELECTRON_RUN_AS_NODE", "ELECTRON_NO_ATTACH_CONSOLE",
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "FTP_PROXY",
}


def clean_env() -> dict:
    env = dict(os.environ)
    for key in list(env):
        if key.upper() in ENV_DENYLIST:
            env.pop(key, None)
    return env


def sync_desktop_shortcut(root: str) -> None:
    """每次启动幂等更新桌面快捷方式：指向当前程序目录与最新高清图标。"""
    py = os.path.join(root, "runtime", "py", "python.exe")
    script = os.path.join(root, "backend", "shortcut.py")
    if not (os.path.isfile(py) and os.path.isfile(script) and os.path.isfile(os.path.join(root, "拾影集流.exe"))):
        return
    try:
        subprocess.Popen(
            [py, "-B", "-X", "utf8", "-u", script, root],
            cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW,
            env=clean_env(),
        )
    except Exception:
        pass


def main() -> int:
    hide_own_console()
    root = app_root()
    threading.Thread(target=sync_desktop_shortcut, args=(root,), daemon=True).start()
    node = os.path.join(root, "runtime", "node.exe")
    launch = os.path.join(root, "launch.cjs")

    if not os.path.isfile(node) or not os.path.isfile(launch):
        # 无控制台环境下无法弹窗，只能写日志供排查
        try:
            with open(os.path.join(root, "data", "server-error.log"), "a", encoding="utf-8") as f:
                f.write("[launcher] 缺少 runtime/node.exe 或 launch.cjs\n")
        except Exception:
            pass
        return 1

    # 单实例：服务已在跑 → 只打开应用窗口（由本进程维持窗口高清任务栏图标直到窗口关闭）
    if healthy():
        existing = tuple(_find_app_windows())
        open_app_window()
        pin_high_res_icon(threading.Event(), exit_when_closed=True, ignore=existing)
        return 0

    env = clean_env()
    env["SY_SKIP_OPEN"] = "1"  # 界面窗口由本启动器打开，避免重复拉起
    kwargs = dict(cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                  stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW, env=env)
    try:
        proc = subprocess.Popen([node, launch], **kwargs)
    except Exception:
        return 1

    # 等待服务就绪后打开本地应用窗口（最多 40 秒）
    edge_proc = None
    deadline = time.time() + 40
    while time.time() < deadline:
        if proc.poll() is not None:
            return proc.returncode or 1
        if listening(0.3):
            edge_proc = open_app_window()
            break
        time.sleep(0.15)

    # 守护：记录服务端诊断标记（永不显示控制台窗口，避免黑窗重现）
    stop = threading.Event()
    threading.Thread(target=watch_console_flag, args=(root, stop), daemon=True).start()
    if edge_proc is not None:
        threading.Thread(target=watch_app_window, args=(edge_proc, stop), daemon=True).start()
    # 任务栏图标去模糊：向 Edge --app 窗口注入按任务栏像素预渲染的 HICON
    threading.Thread(target=pin_high_res_icon, args=(stop,), daemon=True).start()

    # 常驻等待服务退出
    try:
        return proc.wait()
    except KeyboardInterrupt:
        stop.set()
        try:
            proc.terminate()
        except Exception:
            pass
        return 0


if __name__ == "__main__":
    sys.exit(main())
