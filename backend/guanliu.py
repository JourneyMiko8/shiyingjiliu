"""拾影·集流 —— 链接下载内核。

技术路线参考 cshuangyy/videdown (MIT)：
  - yt-dlp --dump-json 解析，B 站 / YouTube 自动附加 --cookies-from-browser 规避 412 / 年龄限制
  - 抖音优先 aweme/detail 公开接口，失败时用本机无头 Edge CDP 捕获页面自身签名请求
  - 下载使用 yt-dlp --newline 实时进度解析，或直链流式下载

所有解析与下载均在本机完成，不依赖第三方解析服务。
"""

from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes
import html
import json
import os
import random
import re
import shutil
import socket
import sqlite3
import struct
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNTIME = ROOT / "runtime"
DATA = ROOT / "data"
DOWNLOADS = DATA / "downloads"
SETTINGS_FILE = DATA / "settings.json"
HISTORY_FILE = DATA / "history.json"
SNAPSHOT_DIR = DATA / "cookie-snapshots"
CREATE_NO_WINDOW = 0x08000000

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
UA_MOBILE = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
)

EDGE_CANDIDATES = (
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
)
CHROME_CANDIDATES = (
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
)

PLATFORMS = {
    "douyin": ("抖音", {"douyin.com", "iesdouyin.com"}),
    "xhs": ("小红书", {"xiaohongshu.com", "xhslink.com", "xhs.link"}),
    "bilibili": ("哔哩哔哩", {"bilibili.com", "b23.tv"}),
    "youtube": ("YouTube", {"youtube.com", "youtu.be"}),
    "kuaishou": ("快手", {"kuaishou.com", "chenzhongtech.com"}),
    "weixin": ("视频号", {"channels.weixin.qq.com", "weixin.qq.com"}),
}

_lock = threading.Lock()
_running: dict[str, subprocess.Popen] = {}
_cancel: set[str] = set()


def _read_json(path: Path, default):
    try:
        # utf-8-sig 兼容早期经 PowerShell 写入的带 BOM JSON（否则 JSONDecodeError 会静默吞掉写入）
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return default


def _write_json(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def settings() -> dict:
    cfg = _read_json(SETTINGS_FILE, {})
    base = cfg.get("dir") or str(DOWNLOADS)
    return {
        "dir": base,
        "wxDir": cfg.get("wxDir") or base,
        "cookieBrowser": cfg.get("cookieBrowser") or "auto",
        "setupDone": bool(cfg.get("setupDone")),
    }


def save_settings(patch: dict) -> dict:
    cfg = settings()
    for key in ("dir", "wxDir", "cookieBrowser"):
        if key in patch:
            cfg[key] = str(patch[key])
    if "setupDone" in patch:
        cfg["setupDone"] = bool(patch["setupDone"])
    _write_json(SETTINGS_FILE, cfg)
    return cfg


def history() -> list[dict]:
    return _read_json(HISTORY_FILE, [])


def add_history(item: dict):
    with _lock:
        rows = _read_json(HISTORY_FILE, [])
        fp = str(item.get("file") or "")
        if fp:
            rows = [r for r in rows if str(r.get("file") or "") != fp]
        rows.insert(0, item)
        _write_json(HISTORY_FILE, rows[:300])


def clear_history(scope: str = "all", delete_files_flag: bool = False):
    from backend import studio
    return studio.clear_history(scope=scope, delete_files_flag=delete_files_flag)


def ytdlp() -> Path:
    for p in (RUNTIME / "yt-dlp.exe", RUNTIME / "py" / "Scripts" / "yt-dlp.exe"):
        if p.is_file():
            return p
    return Path("yt-dlp.exe")


def ffmpeg() -> Path:
    p = RUNTIME / "ffmpeg.exe"
    return p if p.is_file() else Path("ffmpeg.exe")


def browser_name() -> str:
    """videdown 的浏览器探测顺序：Chrome 优先，其次 Edge。"""
    choice = settings()["cookieBrowser"]
    if choice in ("chrome", "edge", "firefox", "brave"):
        return choice
    if choice == "off":
        return ""
    for name, paths in (
        ("chrome", (
            Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
            Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
        )),
        ("edge", EDGE_CANDIDATES),
    ):
        if any(p.is_file() for p in paths):
            return name
    return ""


# ---------------------------------------------------------------------------
# 浏览器 Cookie 快照
#
# Edge/Chrome 运行期间以排他锁持有 Cookies 数据库（连 esentutl / 备份语义都
# 读不了），yt-dlp --cookies-from-browser 会直接报
# "Could not copy Chrome cookie database"（yt-dlp issue #7271）。
# 对策：在浏览器完全退出的瞬间刷新一次快照，此后解析/下载一律读快照，
# 不再受浏览器运行状态影响。
# ---------------------------------------------------------------------------

_BROWSER_USER_DATA = {
    "edge": lambda: Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Edge" / "User Data",
    "chrome": lambda: Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "User Data",
    "brave": lambda: Path(os.environ.get("LOCALAPPDATA", "")) / "BraveSoftware" / "Brave-Browser" / "User Data",
}


def cookie_snapshot(browser: str = "") -> dict:
    """复制浏览器 Cookie 库 + 解密密钥（Local State）到应用快照目录。"""
    name = (browser or browser_name() or "").lower()
    if name not in _BROWSER_USER_DATA:
        return {"ok": False, "error": f"不支持的浏览器：{name or '未检测到浏览器'}（支持 edge / chrome / brave）"}
    src = _BROWSER_USER_DATA[name]()
    if not (src / "Default" / "Network" / "Cookies").is_file():
        return {"ok": False, "error": f"未找到 {name} 的 Cookie 库（Default 配置）。请确认在 {name} 的默认配置中登录过小红书/抖音。"}
    dst = SNAPSHOT_DIR / name
    try:
        (dst / "Default" / "Network").mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src / "Local State", dst / "Local State")
        shutil.copyfile(src / "Default" / "Network" / "Cookies", dst / "Default" / "Network" / "Cookies")
        return {"ok": True, "browser": name, "updated": time.strftime("%Y-%m-%d %H:%M")}
    except PermissionError:
        return {
            "ok": False,
            "error": "浏览器正在运行，Cookie 库被锁定。请从系统托盘完全退出浏览器后，再点一次「刷新 Cookie 快照」（约 2 秒，之后可重新打开浏览器）。",
        }
    except Exception as exc:
        return {"ok": False, "error": f"快照失败：{str(exc)[-200:]}"}


def cookie_snapshot_info() -> dict:
    """设置页展示用：各浏览器快照状态。"""
    snaps = {}
    for name in _BROWSER_USER_DATA:
        p = SNAPSHOT_DIR / name / "Default" / "Network" / "Cookies"
        if p.is_file():
            snaps[name] = {"updated": time.strftime("%Y-%m-%d %H:%M", time.localtime(p.stat().st_mtime))}
    return {"ok": True, "snapshots": snaps, "browser": browser_name()}


def _cookie_profile_arg(browser: str) -> str:
    """构造 --cookies-from-browser 参数值：优先快照目录，其次原浏览器名。"""
    if not browser:
        return ""
    snap = SNAPSHOT_DIR / browser / "Default"
    if (snap / "Network" / "Cookies").is_file():
        return f"{browser}:{snap}"
    return browser


# ---------------------------------------------------------------------------
# 手动粘贴 Cookie
#
# 新版 Chrome/Edge 的 Cookie 采用 App-Bound 加密（v20），且运行期数据库被
# 排他锁定，自动读取在部分环境下不可行。手动粘贴是最可靠的兜底：
# 浏览器 F12 → Network → 任选一个目标站请求 → 复制请求头的 Cookie 值粘贴。
# ---------------------------------------------------------------------------

MANUAL_COOKIE_DIR = DATA / "manual-cookies"

_PLATFORM_COOKIE_HOSTS = {
    "xhs": ".xiaohongshu.com",
    "douyin": ".douyin.com",
    "bilibili": ".bilibili.com",
    "kuaishou": ".kuaishou.com",
    "youtube": ".youtube.com",
}


def _manual_cookie_file(platform: str) -> Path:
    return MANUAL_COOKIE_DIR / f"{platform}.txt"


def _valid_manual_cookie_file(platform: str) -> Path | None:
    """只承认带 '# Manual paste' 标记的文件，忽略 yt-dlp 自动生成的临时 Cookie 文件。

    yt-dlp 以 --cookies 回写时可能把文件头改成 'This file is generated by yt-dlp'，
    若把它误判为用户手动粘贴的登录态，会导致设置页显示已配置、解析却携带不完整 Cookie，
    抖音就会出现 'Fresh cookies ... are needed'。
    """
    f = _manual_cookie_file(platform)
    if not f.is_file():
        return None
    try:
        head = f.read_text(encoding="utf-8", errors="replace")[:256]
    except Exception:
        return None
    return f if "# Manual paste" in head else None


def save_manual_cookie(platform: str, text: str) -> dict:
    """保存手动粘贴的 Cookie（原始 Cookie 头字符串），写为 Netscape 格式。"""
    if platform not in _PLATFORM_COOKIE_HOSTS:
        return {"ok": False, "error": f"不支持的平台：{platform}"}
    MANUAL_COOKIE_DIR.mkdir(parents=True, exist_ok=True)
    f = _manual_cookie_file(platform)
    text = (text or "").strip()
    if not text:
        f.unlink(missing_ok=True)
        return {"ok": True, "platform": platform, "cleared": True}
    lines = " ".join(text.splitlines())
    if lines.lower().startswith("cookie:"):
        lines = lines[7:].strip()
    pairs: list[tuple[str, str]] = []
    for part in lines.split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            k, v = k.strip(), v.strip()
            if k and v and " " not in k:
                pairs.append((k, v))
    if not pairs:
        return {"ok": False, "error": "未解析到 Cookie，请复制完整的 Cookie 头（形如 a=1; b=2）"}
    expire = 2147483647
    rows = ["# Netscape HTTP Cookie File", "# Manual paste"]
    host = _PLATFORM_COOKIE_HOSTS[platform]
    for k, v in pairs:
        rows.append(f"{host}\tTRUE\t/\tFALSE\t{expire}\t{k}\t{v}")
    f.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return {"ok": True, "platform": platform, "count": len(pairs)}


def manual_cookie_text(platform: str) -> str:
    """手动 Cookie 的 'k=v; k=v' 文本；未保存则空串。供 CDP 注入与页面请求。"""
    f = _valid_manual_cookie_file(platform)
    if not f:
        return ""
    out: list[str] = []
    for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("#") or not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) >= 7:
            out.append(f"{parts[5]}={parts[6]}")
    return "; ".join(out)


def manual_cookie_status() -> dict:
    out = {}
    for p in _PLATFORM_COOKIE_HOSTS:
        f = _valid_manual_cookie_file(p)
        if f:
            out[p] = {"updated": time.strftime("%Y-%m-%d %H:%M", time.localtime(f.stat().st_mtime))}
    return {"ok": True, "cookies": out}


def _apply_cookie(cmd: list[str], url: str) -> None:
    """链接下载 / 提取文案专用 Cookie：仅使用设置页手动粘贴的 Cookie。

    与「对标订阅」扫码登录完全隔离，也绝不调用 --cookies-from-browser：
    新版 Chrome/Edge 的 App-Bound(DPAPI/RSA) 加密会产生
    Failed to decrypt (RSA) 噪音，导致小红书等站点解析直接失败。
    无手动 Cookie 时走匿名链路，这是历史上链接解析的默认可用方式。
    """
    plat = platform_for(url)
    f = _valid_manual_cookie_file(plat)
    if f:
        # 复制到独立 scratch 文件供 yt-dlp 回写，避免污染用户手动粘贴的原始 Cookie
        scratch = DATA / "yt-cookies-scratch" / f"{plat}.txt"
        scratch.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(f, scratch)
        cmd += ["--cookies", str(scratch)]
        return
    # 静默使用本地已解密的 Cookie 快照（写为 Netscape 文件），
    # 不再让 yt-dlp 直接读取浏览器数据库，避免 App-Bound/DPAPI/RSA 报错。
    host = _PLATFORM_COOKIE_HOSTS.get(plat)
    if host:
        pairs = _snapshot_cookie_pairs(host)
        if pairs:
            out = MANUAL_COOKIE_DIR / f"{plat}.snapshot.txt"
            _write_netscape(out, pairs, host)
            cmd += ["--cookies", str(out)]


# --- 快照 Cookie 自解密（DPAPI + AES-GCM，仅 v10/v11；v20 需 IElevator 不支持） ---

class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", ctypes.wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi_unprotect(data: bytes) -> bytes:
    blob_in = _DATA_BLOB(len(data), ctypes.create_string_buffer(data, len(data)))
    blob_out = _DATA_BLOB()
    if not ctypes.windll.crypt32.CryptUnprotectData(
        ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)
    ):
        raise OSError(f"winerr={ctypes.GetLastError()}")
    out = ctypes.string_at(blob_out.pbData, blob_out.cbData)
    ctypes.windll.kernel32.LocalFree(blob_out.pbData)
    return out


def _snapshot_aes_key(browser: str) -> bytes | None:
    """从快照（或原位）Local State 解出 AES-256 密钥。"""
    for ls in (SNAPSHOT_DIR / browser / "Local State",
               _BROWSER_USER_DATA.get(browser, lambda: Path())() / "Local State"):
        if not ls.is_file():
            continue
        try:
            state = json.loads(ls.read_text(encoding="utf-8"))
            raw = base64.b64decode((state.get("os_crypt") or {}).get("encrypted_key", ""))
            if raw[:5] == b"DPAPI":
                return _dpapi_unprotect(raw[5:])
        except Exception:
            continue
    return None


def _strip_hash_prefix(pt: bytes) -> str:
    """Chrome v130+ cookie 明文前有 32 字节 host/path/name 哈希，剥掉取可读值。"""
    val = pt.decode("utf-8", errors="replace")
    if len(pt) > 32:
        tail = pt[32:].decode("utf-8", errors="replace")
        head_binary = any(b < 0x20 or b > 0x7E for b in pt[:32])
        if head_binary and tail and all(c == "\t" or 0x20 <= ord(c) < 0xFF or c in "\r\n" for c in tail):
            return tail
    return val


def _snapshot_cookie_pairs(host_substr: str) -> list[tuple[str, str]]:
    """解密快照 Cookie 库中匹配域名的全部 cookie（v10/v11）。"""
    key = None
    db = None
    for b in dict.fromkeys(["acct", browser_name(), "edge", "chrome"]):
        if not b:
            continue
        candidate = SNAPSHOT_DIR / b / "Default" / "Network" / "Cookies"
        if candidate.is_file():
            key = _snapshot_aes_key(b)
            db = candidate
            if key:
                break
    if not db or not key:
        return []
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except Exception:
        return []
    out: list[tuple[str, str]] = []
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro&immutable=1", uri=True)
        rows = con.execute(
            "SELECT name, value, encrypted_value FROM cookies WHERE host_key LIKE ?",
            (f"%{host_substr}%",),
        ).fetchall()
        con.close()
    except Exception:
        return []
    for name, value, blob in rows:
        if value:
            out.append((name, value))
            continue
        if not blob or blob[:3] not in (b"v10", b"v11"):
            continue
        try:
            pt = AESGCM(key).decrypt(blob[3:15], blob[15:], None)
            v = _strip_hash_prefix(pt)
            if v:
                out.append((name, v))
        except Exception:
            continue
    return out


def _write_netscape(path: Path, pairs: list[tuple[str, str]], host: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = ["# Netscape HTTP Cookie File", "# Auto from snapshot"]
    expire = 2147483647
    for k, v in pairs:
        rows.append(f"{host}\tTRUE\t/\tFALSE\t{expire}\t{k}\t{v}")
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")


def _cookie_text_for(plat: str) -> str:
    """链接解析 / 提取文案用 Cookie：手动粘贴 > 本地静默快照；绝不读对标订阅登录态。"""
    text = manual_cookie_text(plat)
    if text:
        return text
    host = _PLATFORM_COOKIE_HOSTS.get(plat)
    if host:
        pairs = _snapshot_cookie_pairs(host)
        if pairs:
            return "; ".join(f"{k}={v}" for k, v in pairs)
    return ""


def platform_for(url: str) -> str:
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    for key, (_, domains) in PLATFORMS.items():
        if any(host == d or host.endswith("." + d) for d in domains):
            return key
    return "web"


_SHORT_HOSTS = re.compile(
    r"(?:^|\.)(?:v\.douyin\.com|xhslink\.com|b23\.tv|v\.kuaishou\.com|"
    r"www\.iesdouyin\.com|t\.xhslink\.com|bili2233\.cn|b23\.wtf)$", re.I,
)


def resolve_short(url: str, timeout: int = 12) -> str:
    """仅对短链域名跟随重定向展开；完整链接原样返回。

    完整链接不能发探测请求：小红书等平台对脚本请求会 302 到 /404/sec_...
    安全闸，污染后续 CDP 捕获与下载地址。快手 /f/<code> 是短链形态，
    必须展开拿到 /short-video/<photoId> 才能提取作品 ID。
    """
    try:
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        path = urllib.parse.urlsplit(url).path or ""
    except Exception:
        return url
    is_short = bool(_SHORT_HOSTS.search(host or "")) or (
        host.endswith("kuaishou.com") and path.startswith("/f/"))
    if not is_short:
        return url
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA}, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.geturl() or url
    except Exception:
        return url


def _decode(data: bytes) -> str:
    for enc in ("utf-8", "gbk", "mbcs"):
        try:
            return data.decode(enc)
        except Exception:
            continue
    return data.decode("utf-8", errors="replace")


def _run(cmd: list[str], timeout: int = 90, cwd: Path | None = None) -> tuple[int, str, str]:
    """运行外部工具；命中宿主阻断（exit=5 空输出）时自动改走一次性执行器通道。

    常驻内核一旦被受限宿主锁定，直接 spawn 会持续返回 exit=5 且无输出；
    procs.run 内置该特征识别与全新身份执行器兜底，是各类解析/下载链路的统一出口。
    """
    from backend import procs
    return procs.run([str(x) for x in cmd], timeout=timeout, cwd=str(cwd or RUNTIME), retries=2)


# ---------------------------------------------------------------------------
# 抖音：公开接口 + 无头浏览器 CDP 回退
# ---------------------------------------------------------------------------

def _extract_image_urls(obj, limit: int = 20) -> list[str]:
    """从各平台图文接口的 images / image_list / imageUrls 等字段提取图片 URL。"""
    out: list[str] = []

    def take(v):
        if isinstance(v, str) and v.startswith("http"):
            if v not in out:
                out.append(v)
        elif isinstance(v, list):
            for s in v:
                if isinstance(s, str) and s.startswith("http") and s not in out:
                    out.append(s)
                elif isinstance(s, dict):
                    for k in ("url_list", "urlList", "url_default", "urlDefault", "url_pre", "urlPre", "url", "src", "imageUrl", "cdnSrc"):
                        take(s.get(k))
                        if out:
                            break

    def walk(x):
        if isinstance(x, list):
            for v in x:
                walk(v)
        elif isinstance(x, dict):
            for k in ("images", "imageList", "image_list", "imageUrls", "image_urls", "pictures", "pic_list", "pictureList", "atlas", "imageGroupEntityVO"):
                if k in x:
                    v = x[k]
                    if isinstance(v, (list, dict)):
                        walk(v)
                    else:
                        take(v)
            for k in ("url_list", "urlList", "url_default", "urlDefault", "url_pre", "urlPre", "url", "src", "imageUrl", "cdnSrc"):
                if k in x:
                    take(x[k])
                    if out:
                        return

    walk(obj)
    return out[:limit]


def _image_note_result(base: dict, images: list[str], source: str) -> dict:
    """本产品只支持视频作品，图文统一明确拒绝，不再生成图文下载项。"""
    raise RuntimeError("暂不支持图文笔记，请提供视频作品链接。")


def _douyin_formats(detail: dict, source: str) -> dict:
    d = detail.get("aweme_detail") or detail
    video = d.get("video") or {}
    quality: dict[str, dict] = {}
    bitrates = video.get("bit_rate") or []
    candidates = list(bitrates) if isinstance(bitrates, list) else []
    candidates.append(video)
    for idx, br in enumerate(candidates):
        addr = br.get("play_addr") if isinstance(br, dict) else None
        if not isinstance(addr, dict):
            continue
        urls = [u for u in (addr.get("url_list") or []) if isinstance(u, str) and u.startswith("http")]
        if not urls:
            continue
        height = int(br.get("height") or addr.get("height") or 0)
        gear = str(br.get("gear_name") or "")
        m = re.search(r"(\d+)", gear)
        if m:
            height = int(m.group(1))
        label = f"{height}p" if height else (gear or "默认清晰度")
        key = str(height or "default")
        size = int(br.get("data_size") or addr.get("data_size") or 0)
        fmt = {
            "id": f"dy_{key}_{idx}",
            "label": label,
            "ext": "mp4",
            "height": height,
            "width": int(br.get("width") or addr.get("width") or 0),
            "size": size,
            "hasAudio": True,
            "directUrl": urls[0],
            "source": source,
        }
        previous = quality.get(key)
        if not previous or fmt["size"] > previous["size"]:
            quality[key] = fmt
    formats = sorted(quality.values(), key=lambda f: f["height"], reverse=True)
    cover = ""
    for k in ("cover", "dynamic_cover", "origin_cover"):
        c = video.get(k) or {}
        urls = c.get("url_list") or []
        if urls:
            cover = urls[0]
            break
    base = {
        "id": str(d.get("aweme_id") or ""),
        "title": str(d.get("desc") or "抖音视频"),
        "author": str((d.get("author") or {}).get("nickname") or ""),
        "cover": cover,
        "duration": int((video.get("duration") or 0) / 1000),
        "platform": "douyin",
    }
    imgs = _extract_image_urls(d.get("images") or [])
    if imgs and not formats:
        return _image_note_result(base, imgs, source)
    return {**base, "kind": "视频", "images": [], "formats": formats}


class _CDP:
    """本地 Chrome DevTools Protocol 最小 WebSocket 客户端。"""

    def __init__(self, url: str, timeout: float = 20.0):
        rest = url[5:]
        hostport, _, path = rest.partition("/")
        host, _, port = hostport.partition(":")
        self.sock = socket.create_connection((host, int(port)), timeout=timeout)
        self.sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET /{path} HTTP/1.1\r\nHost: {hostport}\r\nUpgrade: websocket\r\n"
            f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode())
        raw = b""
        while b"\r\n\r\n" not in raw:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise OSError("CDP handshake failed")
            raw += chunk
        if b"101" not in raw.split(b"\r\n")[0]:
            raise OSError("CDP upgrade rejected")
        self.buf = raw.split(b"\r\n\r\n", 1)[1]
        self.cid = 0
        self.events: list[dict] = []

    def _read(self, n: int) -> bytes:
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise EOFError("CDP closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send(self, obj: dict):
        data = json.dumps(obj).encode("utf-8")
        mask = os.urandom(4)
        head = bytearray([0x81])
        n = len(data)
        if n < 126:
            head.append(0x80 | n)
        elif n < 65536:
            head.append(0x80 | 126)
            head += struct.pack("!H", n)
        else:
            head.append(0x80 | 127)
            head += struct.pack("!Q", n)
        head += mask
        self.sock.sendall(bytes(head) + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv(self) -> dict:
        while True:
            b1, b2 = self._read(2)
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack("!H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", self._read(8))[0]
            if b2 & 0x80:
                mask = self._read(4)
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(self._read(n)))
            else:
                payload = self._read(n)
            op = b1 & 0x0F
            if op == 8:
                raise EOFError("CDP closed")
            if op == 9:
                self.sock.sendall(bytes([0x8A, 0x80]) + os.urandom(4))
                continue
            if op == 1:
                return json.loads(payload)

    def next_event(self) -> dict | None:
        """取一条待处理 CDP 事件；先消费 call() 期间缓存的事件，避免漏掉接口响应。"""
        if self.events:
            return self.events.pop(0)
        try:
            return self.recv()
        except socket.timeout:
            return None

    def call(self, method: str, params: dict | None = None) -> dict:
        self.cid += 1
        cid = self.cid
        # 轮询模式下 sock 超时被调短（便于定时滚动），命令调用需临时放宽，避免误报超时
        prev_to = self.sock.gettimeout()
        if prev_to is not None and prev_to < 8.0:
            self.sock.settimeout(10.0)
        try:
            self.send({"id": cid, "method": method, "params": params or {}})
            while True:
                msg = self.recv()
                if msg.get("id") == cid:
                    return msg.get("result") or {}
                if msg.get("method"):
                    self.events.append(msg)
                    if len(self.events) > 400:
                        del self.events[:len(self.events) - 400]
        finally:
            if prev_to is not None:
                self.sock.settimeout(prev_to)

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass


def _buvid3() -> str:
    """生成随机 buvid3，避免 B站 WAF 412 风控（无需真实登录 Cookie）。"""
    body = "".join(random.choice("0123456789abcdef") for _ in range(28))
    return f"infoc{body}{int(time.time())}"


def _bili_json(api: str, referer: str = "https://www.bilibili.com/") -> dict:
    req = urllib.request.Request(api, headers={
        "User-Agent": UA,
        "Referer": referer,
        "Origin": "https://www.bilibili.com",
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Cookie": f"buvid3={_buvid3()}",
    })
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)


def _parse_bilibili(url: str) -> dict:
    """B站公开 API 解析，失败时回退 yt-dlp。"""
    m = re.search(r"(BV[0-9A-Za-z]{10})", url)
    if not m:
        # BV 号固定 10 位；出现 9 位说明链接被截断，直接给出明确提示
        short = re.search(r"(BV[0-9A-Za-z]{9})(?![0-9A-Za-z])", url)
        if short:
            raise RuntimeError(
                f"BV 号不完整（{short.group(1)} 只有 9 位，正常应为 10 位），"
                "请重新复制完整链接后再试。"
            )
        return _ytdlp_result(_ytdlp_info(url), url)
    bvid = m.group(1)
    try:
        ref = f"https://www.bilibili.com/video/{bvid}/"
        view = _bili_json(f"https://api.bilibili.com/x/web-interface/view?bvid={bvid}", ref)
        if view.get("code") != 0:
            code = view.get("code")
            msg = view.get("message") or "视频不存在或已删除"
            if code == -404 or "啥都木有" in str(msg):
                raise RuntimeError(
                    f"B站查无此视频（-404）：BV 号 {bvid} 不存在、已删除或已转为私密，"
                    "请确认链接本身是否有效。"
                )
            raise RuntimeError(f"B站视频信息获取失败：{msg}（code={code}）")
        data = view["data"]
        cid = data.get("cid")
        if not cid:
            raise RuntimeError("未获取到 B站视频 cid。")
        qn = 64
        play = _bili_json(
            f"https://api.bilibili.com/x/player/playurl?bvid={bvid}&cid={cid}"
            f"&qn={qn}&fnver=0&fnval=0&fourk=0", ref,
        )
        if play.get("code") != 0:
            return _ytdlp_result(_ytdlp_info(url), url)
    except RuntimeError:
        raise
    except Exception as e:
        try:
            return _ytdlp_result(_ytdlp_info(url), url)
        except Exception as e2:
            raise RuntimeError(
                f"B站接口请求异常（{e}），yt-dlp 回退也失败：{e2}"
            )
    qmap = {16: "360p", 32: "480p", 64: "720p", 80: "1080p", 112: "1080p+", 116: "1080p60"}
    hmap = {16: 360, 32: 480, 64: 720, 80: 1080, 112: 1080, 116: 1080}
    formats = []
    for d in ((play.get("data") or {}).get("durl") or []):
        q = int(d.get("quality") or qn)
        formats.append({
            "id": str(q), "label": qmap.get(q, f"画质 {q}"),
            "ext": "mp4", "height": hmap.get(q, 0), "width": 0,
            "size": int(d.get("size") or 0), "hasAudio": True,
            "directUrl": d.get("url") or "", "source": "B站开放接口",
        })
    if not formats:
        return _ytdlp_result(_ytdlp_info(url), url)
    return {
        "id": bvid,
        "title": str(data.get("title") or bvid),
        "author": str((data.get("owner") or {}).get("name") or ""),
        "cover": str(data.get("pic") or ""),
        "duration": int(data.get("duration") or 0),
        "platform": "bilibili",
        "webpageUrl": url,
        "kind": "视频",
        "images": [],
        "formats": formats,
    }


def _ks_init_state_photo(page: str) -> dict | None:
    """从快手移动版页面 window.INIT_STATE 中提取作品对象（含 mainMvUrls 直链）。"""
    m = re.search(r"window\.INIT_STATE\s*=", page)
    if not m:
        return None
    s = page.find("{", m.start())
    if s < 0:
        return None
    depth = 0
    end = -1
    in_str = False
    esc = False
    for j in range(s, len(page)):
        ch = page[j]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                end = j + 1
                break
    if end < 0:
        return None
    try:
        js = json.loads(page[s:end])
    except Exception:
        return None

    def walk(o):
        if isinstance(o, dict):
            if isinstance(o.get("mainMvUrls"), list) and o["mainMvUrls"]:
                return o
            for v in o.values():
                got = walk(v)
                if got:
                    return got
        elif isinstance(o, list):
            for v in o:
                got = walk(v)
                if got:
                    return got
        return None

    return walk(js)


def _parse_kuaishou(url: str) -> dict:
    """快手：visionVideoDetail GraphQL 公开接口 + 页面 SSR 回退。"""
    resolved = resolve_short(url)
    m = (re.search(r"/short-video/([A-Za-z0-9_-]+)", resolved)
         or re.search(r"/fw/photo/([A-Za-z0-9_-]+)", resolved)
         or re.search(r"/photo/([A-Za-z0-9_-]+)", resolved))
    photo_id = m.group(1) if m else None
    if not photo_id:
        raise RuntimeError("无法从快手链接提取作品 ID，请确认链接完整。")

    query = (
        "query visionVideoDetail($photoId: String, $type: String, $page: String, $webPageArea: String) {"
        " visionVideoDetail(photoId: $photoId, type: $type, page: $page, webPageArea: $webPageArea) {"
        " status type author { id name headerUrl }"
        " photo { id caption coverUrl photoUrl photoH265Url mainMvUrls { url }"
        " manifest { adaptationSet { representation { url backupUrl } } } } } }"
    )
    payload = json.dumps({
        "operationName": "visionVideoDetail",
        "variables": {"photoId": photo_id, "type": "video", "page": "short-video", "webPageArea": ""},
        "query": query,
    }).encode("utf-8")
    detail = None
    ck = _cookie_text_for("kuaishou")
    base_headers = {
        "Content-Type": "application/json",
        "Origin": "https://www.kuaishou.com",
        "Referer": resolved,
        "Accept": "application/json, text/plain, */*",
    }
    if ck:
        base_headers["Cookie"] = ck
    for ua in (UA, UA_MOBILE):
        try:
            headers = dict(base_headers)
            headers["User-Agent"] = ua
            req = urllib.request.Request("https://www.kuaishou.com/graphql", data=payload, headers=headers)
            with urllib.request.urlopen(req, timeout=12) as r:
                js = json.load(r)
            d = ((js.get("data") or {}).get("visionVideoDetail") or {})
            if d.get("photo"):
                detail = d
                break
        except Exception:
            continue

    if not detail:
        # 页面 SSR 回退：快手移动版页面内嵌 window.INIT_STATE（外层键名做了字符
        # +1 位移混淆，作品数据本身是明文 JSON），匿名即可完整拿到作品与直链。
        try:
            ssr_headers = {"User-Agent": UA_MOBILE, "Referer": "https://www.kuaishou.com/"}
            if ck:
                ssr_headers["Cookie"] = ck
            req = urllib.request.Request(resolved, headers=ssr_headers)
            with urllib.request.urlopen(req, timeout=12) as r:
                page = r.read().decode("utf-8", errors="replace")
            photo_node = _ks_init_state_photo(page)
            if photo_node:
                detail = {
                    "photo": photo_node,
                    "author": {"name": photo_node.get("userName") or ""},
                }
        except Exception:
            pass

    if not detail:
        # 无头浏览器捕获页面 graphql 响应（带登录态 Cookie 注入）
        for data in _cdp_capture_json(
                resolved, ("graphql", "visionVideoDetail"), timeout=28,
                inject=(ck, ".kuaishou.com") if ck else None):
            d = ((data.get("data") or {}).get("visionVideoDetail") or {})
            if d.get("photo"):
                detail = d
                break

    if not detail:
        raise RuntimeError("快手解析受限（可能触发风控）。请确认链接有效，或先在浏览器登录快手后重试。")
    photo = detail["photo"]
    variants: list[dict] = []
    seen_urls: set[str] = set()

    def _add_variant(u, meta: dict | None = None) -> None:
        # 快手 manifest 的 url / backupUrl 可能是字符串或字符串列表
        if isinstance(u, (list, tuple)):
            for x in u:
                _add_variant(x, meta)
            return
        if not isinstance(u, str) or not u or "m3u8" in u or u in seen_urls:
            return
        seen_urls.add(u)
        meta = meta or {}
        variants.append({
            "url": u,
            "height": int(meta.get("height") or 0),
            "width": int(meta.get("width") or 0),
            "quality": str(meta.get("quality") or meta.get("qualityLabel") or ""),
            "size": int(meta.get("size") or 0),
        })

    for item in photo.get("mainMvUrls") or []:
        if isinstance(item, dict):
            _add_variant(item.get("url"), item)
        else:
            _add_variant(str(item))
    for key in ("photoUrl", "photoH265Url"):
        _add_variant(photo.get(key))
    for aSet in ((photo.get("manifest") or {}).get("adaptationSet") or []):
        for rep in aSet.get("representation") or []:
            if not isinstance(rep, dict):
                continue
            for k in ("url", "backupUrl"):
                _add_variant(rep.get(k), rep)
    imgs = _extract_image_urls(photo.get("images") or photo.get("imageUrls") or photo.get("image_list") or detail.get("images") or [])
    cover = str(photo.get("coverUrl") or "")
    if not cover:
        for cu in photo.get("coverUrls") or []:
            u = cu.get("url") if isinstance(cu, dict) else str(cu)
            if u:
                cover = u
                break
    base = {
        "id": str(photo.get("id") or photo.get("photoId") or photo_id),
        "title": str(photo.get("caption") or "快手视频"),
        "author": str((detail.get("author") or {}).get("name") or photo.get("userName") or ""),
        "cover": cover,
        "duration": int((photo.get("duration") or 0) / 1000),
        "platform": "kuaishou",
        "webpageUrl": resolved,
    }
    if imgs and not variants:
        return _image_note_result(base, imgs, "快手网页接口")
    if not variants:
        raise RuntimeError("已获取快手作品信息，但未找到可下载的播放地址。")
    formats = []
    for i, v in enumerate(variants[:6]):
        h = v["height"]
        label = f"{h}p" if h else ("无水印原画" if i == 0 else f"清晰度 {i + 1}")
        if v["quality"] and not h:
            label = v["quality"]
        formats.append({
            "id": f"ks_{i}", "label": label,
            "ext": "mp4", "height": h, "width": v["width"], "size": v["size"],
            "hasAudio": True, "directUrl": v["url"], "source": "快手网页接口",
        })
    return {**base, "kind": "视频", "images": [], "formats": _dedupe_formats(formats)}


def _normalize_aweme(data: dict | None) -> dict | None:
    """抖音部分接口返回 aweme_details（列表），统一成 aweme_detail。"""
    if not isinstance(data, dict):
        return None
    if data.get("aweme_detail"):
        return data
    details = data.get("aweme_details")
    if isinstance(details, list) and details and isinstance(details[0], dict):
        out = dict(data)
        out["aweme_detail"] = details[0]
        return out
    return None


def _cdp_warmup_url(url: str) -> str:
    """按目标站点返回能稳定下发反爬 Cookie（__ac_signature / ttwid 等）的首页。"""
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if "douyin.com" in host or "iesdouyin.com" in host:
        return "https://www.douyin.com/"
    if "xiaohongshu.com" in host or "rednote.com" in host or "xhslink.com" in host:
        return "https://www.xiaohongshu.com/explore"
    if "kuaishou.com" in host:
        return "https://www.kuaishou.com/"
    return ""


class _DouyinUnavailable(RuntimeError):
    """作品明确被平台标记为删除 / 私密 / 仅作者可见，并非 Cookie 或登录态问题。"""


def _douyin_cdp(url: str, timeout: int = 35) -> dict | None:
    """用反检测无头 Edge 预热首页后打开视频页，捕获页面自身收到的 aweme/detail JSON。"""
    ck = _cookie_text_for("douyin")
    inject = (ck, ".douyin.com") if ck else None
    filtered: list[str] = []

    def _on_response(data: dict, _req_url: str) -> bool:
        if data.get("aweme_detail") or data.get("aweme_details"):
            return True
        msg = str((data.get("filter_detail") or {}).get("detail_msg") or "")
        if msg:
            filtered.append(msg)
            return True
        return False

    for data in _cdp_capture_json(url, ("aweme/detail", "aweme/v1/web/aweme"),
                                  timeout=timeout, inject=inject, warmup=True,
                                  on_response=_on_response):
        norm = _normalize_aweme(data)
        if norm and (norm.get("aweme_detail") or norm.get("aweme_details")):
            return norm
    if filtered:
        raise _DouyinUnavailable(filtered[0])
    return None


def _cdp_capture_json(url: str, matchers: tuple[str, ...], timeout: int = 35,
                      inject: tuple[str, str] | None = None,
                      warmup: bool = True, with_url: bool = False,
                      early_exit: bool = True, scroll: bool = False,
                      max_rounds: int = 12, on_response=None) -> list[dict]:
    """用隔离的反检测无头 Edge 捕获页面自身发出的接口 JSON 响应。

    关键：抖音 / 小红书 / 快手均对 headless 指纹与无 Cookie 请求做风控，必须先
    访问站点首页获取 __ac_signature / ttwid 等签名 Cookie，再打开目标作品页。
    inject=(cookie_text, domain) 时，导航前把手动 Cookie 注入浏览器（Network.setCookie）。

    scroll=True 时按轮次滚动页面，持续捕获分页接口（aweme/post、user_posted 等），
    直到达到 max_rounds、超时，或 on_response(data, req_url) 返回 True。
    """
    # 优先本机 Chrome：实测 Chrome 游客态可正常触发抖音 aweme/post，Edge 常被风控拦截
    edge = next((p for p in CHROME_CANDIDATES + EDGE_CANDIDATES if p.is_file()), None)
    if not edge:
        return []
    profile = tempfile.mkdtemp(prefix="shiying_edge_")
    cmd = [
        str(edge), "--headless=new", "--disable-gpu", "--no-first-run",
        "--no-default-browser-check", "--disable-extensions",
        "--disable-background-networking", "--disable-blink-features=AutomationControlled",
        "--window-size=1366,900", "--remote-debugging-port=0",
        f"--user-data-dir={profile}", "about:blank",
    ]
    proc = None
    ws = None
    found: list[dict] = []
    devtools_file = Path(profile) / "DevToolsActivePort"
    try:
        for attempt in range(3):
            proc = subprocess.Popen(
                cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
            )
            deadline = time.time() + 8
            while time.time() < deadline and not devtools_file.is_file():
                if proc.poll() is not None:
                    break
                time.sleep(0.2)
            if devtools_file.is_file():
                break
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                pass
            shutil.rmtree(profile, ignore_errors=True)
            profile = tempfile.mkdtemp(prefix="shiying_edge_")
            cmd = [c if not c.startswith("--user-data-dir=") else f"--user-data-dir={profile}" for c in cmd]
            devtools_file = Path(profile) / "DevToolsActivePort"
        if not devtools_file.is_file():
            return []
        target_port = devtools_file.read_text(encoding="utf-8", errors="replace").splitlines()[0]
        with urllib.request.urlopen(f"http://127.0.0.1:{target_port}/json/list", timeout=5) as r:
            pages = json.load(r)
        target = next((p for p in pages if p.get("type") == "page"), None)
        if not target:
            return []
        ws = _CDP(target["webSocketDebuggerUrl"], timeout=timeout)
        ws.call("Page.enable")
        ws.call("Network.enable")
        ws.call("Network.setUserAgentOverride", {"userAgent": UA})
        try:
            ws.call("Emulation.setLocaleOverride", {"locale": "zh-CN"})
        except Exception:
            pass
        if inject:
            text, inject_domain = inject
            for kv in text.split(";"):
                if "=" not in kv:
                    continue
                k, v = kv.split("=", 1)
                k, v = k.strip(), v.strip()
                if not k or not v:
                    continue
                try:
                    ws.call("Network.setCookie", {"name": k, "value": v, "domain": inject_domain, "path": "/"})
                except Exception:
                    pass

        def _scroll_feed() -> None:
            """驱动抖音 / 小红书真正的内容滚动容器（window.scrollTo 对其无效）。"""
            js = (
                "(() => {"
                "const els = [...document.querySelectorAll('*')].filter(e => {"
                "const s = getComputedStyle(e);"
                "return (s.overflowY === 'auto' || s.overflowY === 'scroll') && "
                "e.scrollHeight - e.clientHeight > 60;"
                "}).sort((a,b) => (b.scrollHeight-b.clientHeight)-(a.scrollHeight-a.clientHeight));"
                "let moved = 0, y = 450;"
                "for (const e of els.slice(0, 4)) {"
                "const before = e.scrollTop;"
                "e.scrollTop = Math.min(e.scrollHeight, e.scrollTop + Math.max(700, e.clientHeight * 0.92));"
                "if (e.scrollTop > before) { moved++; if (moved === 1) {"
                "const r = e.getBoundingClientRect(); y = Math.max(80, Math.min(innerHeight - 80, r.top + r.height * 0.6));"
                "}}"
                "}"
                "return JSON.stringify({n: els.length, moved, y});"
                "})()"
            )
            y = 500
            try:
                r = ws.call("Runtime.evaluate", {"expression": js, "returnByValue": True})
                val = ((r.get("result") or {}).get("value")) or ""
                y = json.loads(val).get("y", 500) if isinstance(val, str) and val.startswith("{") else 500
            except Exception:
                pass
            # 仿 xmt：先把鼠标悬停到作品网格中央，再发大步长滚轮，避免滚动落在侧栏/空白区
            try:
                ws.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": 700, "y": y})
                ws.call("Input.dispatchMouseEvent", {
                    "type": "mouseWheel", "x": 700, "y": y,
                    "deltaX": 0, "deltaY": 3200, "pointerType": "mouse",
                })
            except Exception:
                pass

        def _harvest(seconds: float, do_early_exit: bool = False, do_scroll: bool = False,
                     rounds_limit: int = 12) -> None:
            end = time.time() + seconds
            last_scroll = time.time()
            rounds = 0
            stagnant = 0
            last_hit = time.time()
            limit = 120 if do_scroll else 3
            # responseReceived 只代表响应头到达，此时 getResponseBody 常返回空串；
            # 必须等 loadingFinished 再取 body（实测抖音 2.2MB JSON 首屏 20 条）。
            pending: dict[str, str] = {}
            ws.sock.settimeout(0.4)
            try:
                while time.time() < end and len(found) < limit:
                    # 关键：按真实时间驱动滚动，不能依赖 recv() 超时——
                    # 抖音 / 小红书持续下发埋点事件时 recv() 永不超时，会导致只拿到首屏。
                    if do_scroll and time.time() - last_scroll >= 2.2:
                        if rounds >= rounds_limit:
                            break
                        last_scroll = time.time()
                        rounds += 1
                        stagnant += 1
                        _scroll_feed()
                        if found and stagnant >= 6 and time.time() - last_hit >= 6:
                            break
                    msg = ws.next_event()
                    if msg is None:
                        continue
                    method = msg.get("method")
                    params = msg.get("params") or {}
                    rid = params.get("requestId") or ""
                    if method == "Network.loadingFailed":
                        pending.pop(rid, None)
                        continue
                    if method == "Network.responseReceived":
                        resp = params.get("response") or {}
                        req_url = resp.get("url") or ""
                        if resp.get("status") == 200 and rid and any(m in req_url for m in matchers):
                            pending[rid] = req_url
                        continue
                    if method != "Network.loadingFinished" or rid not in pending:
                        continue
                    req_url = pending.pop(rid)
                    try:
                        body = ws.call("Network.getResponseBody", {"requestId": rid})
                        text = body.get("body") or ""
                        if body.get("base64Encoded"):
                            text = base64.b64decode(text).decode("utf-8", errors="replace")
                        if not text:
                            continue
                        data = json.loads(text)
                        if isinstance(data, dict) and data:
                            # 剔除空壳响应（如 aweme_detail: {}），避免误判为成功
                            if any(data.get(k) for k in ("aweme_detail", "aweme_details", "aweme_list", "user", "data", "items",
                                                         "visionVideoDetail", "status_code", "filter_detail")):
                                found.append({"url": req_url, "data": data} if with_url else data)
                                last_hit = time.time()
                                stagnant = 0
                                if on_response is not None and on_response(data, req_url) is True:
                                    return
                                inner = data.get("data") if isinstance(data.get("data"), dict) else {}
                                has_more = data.get("has_more", inner.get("has_more"))
                                if do_scroll and has_more in (False, 0, "0", "false") and len(found) >= 1:
                                    return
                                notes = inner.get("notes")
                                if not do_scroll and (
                                    (do_early_exit and any(data.get(k) for k in
                                                           ("aweme_detail", "aweme_details", "visionVideoDetail"))) or
                                    (with_url and (data.get("aweme_list") or notes))
                                ):
                                    return
                    except Exception:
                        continue
            finally:
                try:
                    ws.sock.settimeout(timeout)
                except Exception:
                    pass

        warm = _cdp_warmup_url(url) if warmup else ""
        if warm:
            ws.call("Page.navigate", {"url": warm})
            _harvest(3.5)
        ws.call("Page.navigate", {"url": url})
        _harvest(timeout, do_early_exit=early_exit, do_scroll=scroll, rounds_limit=max_rounds)
        return found
    except Exception:
        return found
    finally:
        if ws:
            ws.close()
        if proc:
            try:
                proc.terminate()
                proc.wait(timeout=4)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        shutil.rmtree(profile, ignore_errors=True)


def _parse_xhs_html(url: str) -> dict | None:
    """抓取笔记页并解析 window.__INITIAL_STATE__（匿名不填充数据时需手动 Cookie）。"""
    headers = {
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9",
    }
    ck = _cookie_text_for("xhs")
    if ck:
        headers["Cookie"] = ck
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            page = r.read().decode("utf-8", errors="replace")
        m = re.search(r"window\.__INITIAL_STATE__\s*=\s*(\{.*?\})</script>", page, re.S)
        if not m:
            return None
        # SSR JSON 里的 undefined 不是合法 JSON 字面量，先归一成 null
        data = json.loads(m.group(1).replace("undefined", "null"))
    except Exception:
        return None
    detail = ((data.get("note") or {}).get("noteDetailMap") or {})
    for _, nd in detail.items():
        note = nd.get("note") or {}
        stream = (((note.get("video") or {}).get("media") or {}).get("stream") or {})
        urls: list[str] = []
        for key in ("h264", "h265", "av1", "origin"):
            for s in stream.get(key) or []:
                u = s.get("masterUrl") or ""
                if u and u not in urls:
                    urls.append(u)
        imgs = _extract_image_urls(note.get("imageList") or note.get("image_list") or [])
        cover = imgs[0] if imgs else ""
        user = note.get("user") or {}
        base = {
            "id": str(note.get("noteId") or note.get("id") or ""),
            "title": str(note.get("title") or note.get("desc") or "小红书笔记").strip()[:80],
            "author": str(user.get("nickname") or user.get("nickName") or ""),
            "cover": cover,
            "duration": int(((note.get("video") or {}).get("duration") or 0) / 1000) or 0,
            "platform": "xhs",
            "webpageUrl": url,
        }
        if not urls and imgs:
            return None  # 图文笔记不在支持范围
        if not urls:
            continue
        return {
            **base, "kind": "视频", "images": [],
            "formats": [
                {
                    "id": f"xhss_{i}", "label": "高清" if i == 0 else f"备用源 {i + 1}",
                    "ext": "mp4", "height": 0, "width": 0, "size": 0,
                    "hasAudio": True, "directUrl": u, "source": "小红书页面",
                }
                for i, u in enumerate(urls[:4])
            ],
        }
    return None


def _xhs_result_from_payloads(payloads: list, page_url: str) -> dict | None:
    """从捕获的 feed/note 接口响应中提取第一条可下载的视频笔记。"""
    for data in payloads:
        items = ((data.get("data") or {}).get("items") or [])
        for item in items:
            card = item.get("note_card") or {}
            video = card.get("video") or {}
            streams = ((video.get("media") or {}).get("stream") or {})
            urls = []
            for key in ("h264", "h265", "av1"):
                for s in streams.get(key) or []:
                    u = s.get("master_url") or ""
                    if u and u not in urls:
                        urls.append(u)
                    for alt in s.get("backup_urls") or []:
                        if alt and alt not in urls:
                            urls.append(alt)
            imgs = _extract_image_urls(card.get("image_list") or card.get("images") or [])
            cover = ((card.get("cover") or {}).get("url_default") or "")
            if not cover and imgs:
                cover = imgs[0]
            base = {
                "id": str(item.get("id") or ""),
                "title": str(card.get("title") or card.get("desc") or "小红书笔记"),
                "author": str((card.get("user") or {}).get("nickname") or ""),
                "cover": cover,
                "duration": int((video.get("duration") or 0) / 1000),
                "platform": "xhs",
                "webpageUrl": page_url,
            }
            if not urls and imgs:
                raise RuntimeError("暂不支持图文笔记，请提供小红书视频笔记链接。")
            if not urls:
                continue
            formats = []
            for i, u in enumerate(urls[:4]):
                formats.append({
                    "id": f"xhs_{i}", "label": "1080p" if i == 0 else f"清晰度 {i + 1}",
                    "ext": "mp4", "height": 0, "width": 0, "size": 0,
                    "hasAudio": True, "directUrl": u, "source": "小红书页面",
                })
            return {**base, "kind": "视频", "images": [], "formats": formats}
    return None


def _decode_xhs_login_redirect(url: str) -> str:
    """分享短链被 302 到登录中转页（…/login?redirectPath=http%3A%2F%2F…）时，
    解码出真正的笔记地址，避免拿登录页去解析。"""
    if "/login" not in url or "redirectPath=" not in url:
        return url
    try:
        from urllib.parse import parse_qs, urlparse
        rp = (parse_qs(urlparse(url).query).get("redirectPath") or [""])[0]
        if not rp:
            return url
        if rp.startswith("//"):
            rp = "https:" + rp
        elif rp.startswith("/"):
            rp = "https://www.xiaohongshu.com" + rp
        return rp if "xiaohongshu.com" in rp else url
    except Exception:
        return url


def _parse_xhs(url: str) -> dict:
    """小红书链接解析：匿名优先，若设置页粘贴过 Cookie 则注入；与对标订阅扫码登录无关。

    三级兜底：① 短链登录中转页解码 → ② 接口捕获 → ③ 浏览器导航拿带 xsec_token
    的最终地址再捕获（风控只对无 token 的直连拦，真实浏览器导航往往能拿到）。
    """
    resolved = _decode_xhs_login_redirect(resolve_short(url))
    ck = _cookie_text_for("xhs")
    inject = (ck, ".xiaohongshu.com") if ck else None
    matchers = ("api/sns/web/v1/feed", "api/sns/web/v1/note")
    payloads = _cdp_capture_json(resolved, matchers, timeout=15, inject=inject)
    result = _xhs_result_from_payloads(payloads, resolved)
    if result:
        return result
    # 兜底：让真实 Chromium 走完短链重定向，捕获带 xsec_token 的最终笔记地址后重试
    try:
        nav = _cdp_capture_json(url, matchers, timeout=22, inject=inject,
                                warmup=True, with_url=True)
        tokened = next((it.get("url") or "" for it in nav
                        if isinstance(it, dict) and "xsec_token=" in (it.get("url") or "")), "")
        if tokened:
            payloads = _cdp_capture_json(tokened, matchers, timeout=12, inject=inject)
            result = _xhs_result_from_payloads(payloads, tokened)
            if result:
                return result
    except Exception:
        pass
    # 页面直抓（无 Cookie 时小红书不填充数据，有手动 Cookie 则带登录态）
    html_result = _parse_xhs_html(resolved)
    if html_result:
        return html_result
    try:
        raw = _ytdlp_info(resolved, force_cookie=bool(ck), timeout=25, single_attempt=True)
        return _ytdlp_result(raw, resolved)
    except RuntimeError as exc:
        if "暂不支持图文笔记" in str(exc):
            raise
        detail = str(exc).strip().splitlines()[-1][:160] if str(exc).strip() else ""
        # 底层浏览器/系统的 RSA / DPAPI 解密失败对用户无意义，隐藏技术噪音
        if any(k in detail.lower() for k in ("decrypt", "rsa", "dpapi", "please report this issue")):
            detail = "平台要求登录态或分享链接已过期"
        raise RuntimeError(
            "小红书链接暂时解析失败（多为平台风控、缺少 xsec_token 或分享链接过期）。"
            "请从 App 复制完整分享链接，或在「设置 → 小红书 Cookie」粘贴浏览器登录态后重试；"
            "此处不需要在对标订阅中扫码登录。"
            + (f" 详情：{detail}" if detail else "")
        )


def _parse_douyin(url: str) -> dict:
    resolved = resolve_short(url)
    if re.search(r"/note/(\d+)", resolved):
        raise RuntimeError("暂不支持图文笔记，请提供抖音视频链接（/video/ 或分享链接中的视频作品）。")
    m = (re.search(r"/video/(\d+)", resolved)
         or re.search(r"modal_id=(\d+)", resolved)
         or re.search(r"aweme_id=(\d+)", resolved))
    vid = m.group(1) if m else None
    if vid and "/video/" not in resolved:
        # 把 /jingxuan?modal_id=... 等非作品页归一成 yt-dlp 可识别的作品页
        resolved = f"https://www.douyin.com/video/{vid}"
    if not vid:
        # 短链展开失败时，尝试从分享文案中的 16~20 位作品 ID 兜底
        m2 = re.search(r"(\d{17,19})", url)
        if m2:
            vid = m2.group(1)
            resolved = f"https://www.douyin.com/video/{vid}"
        else:
            raise RuntimeError("无法从抖音链接提取视频 ID，请确认链接完整或重新复制分享口令。")
    # 先走反检测浏览器捕获（稳定拿签名 Cookie 与页面自身 detail JSON）；
    # 直接请求官方接口在当前风控下几乎恒 403，仅在浏览器路径失败时兜底。
    data = None
    try:
        data = _douyin_cdp(resolved)
    except _DouyinUnavailable as exc:
        raise RuntimeError(f"该抖音作品已删除或设为私密/仅作者可见，无法解析：{exc}") from exc
    except Exception:
        data = None
    if not data:
        api = (
            f"https://www.douyin.com/aweme/v1/web/aweme/detail/"
            f"?aweme_id={vid}&aid=6383&channel=channel_pc_web&detail_list=1"
        )
        req = urllib.request.Request(api, headers={
            "User-Agent": UA,
            "Referer": "https://www.douyin.com/",
            "Accept": "application/json",
            "Accept-Language": "zh-CN,zh;q=0.9",
        })
        try:
            with urllib.request.urlopen(req, timeout=8) as r:
                data = _normalize_aweme(json.load(r))
        except Exception:
            data = None
    if not data:
        try:
            raw = _ytdlp_info(resolved, force_cookie=True, timeout=30, single_attempt=True)
        except RuntimeError as e:
            msg = str(e)
            if any(k in msg.lower() for k in ("cookie", "403", "unsupported", "fresh")):
                raise RuntimeError(
                    "抖音解析受限：浏览器捕获与匿名接口均未通过风控。请确认作品仍公开在架；"
                    "若为公开作品，可在「设置 → 抖音 Cookie」粘贴浏览器登录态后重试。"
                    "详情：" + msg[-180:]
                )
            raise
        return _ytdlp_result(raw, resolved)
    result = _douyin_formats(data, "抖音网页接口")
    result["webpageUrl"] = resolved
    if not result["formats"]:
        raise RuntimeError("已获取视频信息，但未找到可下载的播放地址（作品可能已下架或需登录）。")
    return result


# ---------------------------------------------------------------------------
# yt-dlp：videdown 参数策略
# ---------------------------------------------------------------------------

def _ytdlp_extract_inproc(url: str, use_cookie: bool, timeout: int = 120) -> dict:
    """进程内直接调用 yt_dlp 库解析，彻底绕开受限宿主对子进程的拦截（exit=5）。"""
    import contextlib
    import io
    import yt_dlp

    log = io.StringIO()

    class _Quiet:
        def debug(self, m): pass
        def info(self, m): pass
        def warning(self, m): pass
        def error(self, m): log.write(str(m) + "\n")

    opts = {
        "quiet": True, "no_warnings": True, "noplaylist": True, "nocheckcertificate": True,
        "http_headers": {"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"},
        "socket_timeout": max(10, min(timeout, 60)),
        "logger": _Quiet(),
    }
    if use_cookie:
        cmd_probe: list[str] = []
        _apply_cookie(cmd_probe, url)
        if "--cookies" in cmd_probe:
            opts["cookiefile"] = cmd_probe[cmd_probe.index("--cookies") + 1]
    with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
        with yt_dlp.YoutubeDL(opts) as ydl:
            return ydl.extract_info(url, download=False)


def _ytdlp_info(url: str, force_cookie: bool = False, timeout: int = 120,
                single_attempt: bool = False) -> dict:
    plat = platform_for(url)
    need_cookie = force_cookie or plat in ("bilibili", "youtube")
    attempts = [bool(need_cookie)] if single_attempt else ([True, False] if need_cookie else [False])
    last_err = ""
    for use_cookie in attempts:
        # 首选进程内解析：无子进程创建，不受宿主阻断影响，也不产生浏览器解密噪音
        try:
            return _ytdlp_extract_inproc(url, use_cookie, timeout)
        except Exception as exc:
            last_err = str(exc)[-600:]
            # 进程内已真实执行到平台接口（有业务错误）时不再重复 spawn
            if not any(k in last_err.lower() for k in ("unable to download", "network is unreachable", "timed out")):
                continue
        cmd = [
            str(ytdlp()), "--dump-json", "--no-playlist", "--no-check-certificates",
            "--user-agent", UA,
            "--add-header", "Accept-Language:zh-CN,zh;q=0.9,en;q=0.8",
        ]
        if use_cookie:
            _apply_cookie(cmd, url)
        if plat == "youtube":
            cmd += ["--js-runtimes", f"node:{RUNTIME / 'node.exe'}"]
        cmd.append(url)
        try:
            code, out, err = _run(cmd, timeout=timeout)
        except subprocess.TimeoutExpired:
            last_err = "解析超时，请检查网络或重试。"
            continue
        if code == 0:
            for line in reversed(out.splitlines()):
                line = line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    return json.loads(line)
                except Exception:
                    continue
        last_err = (err or out).strip()[-600:] or f"解析进程无输出（退出码 {code}）"
    raise RuntimeError(last_err or "解析失败，请检查链接与网络。")


def _ytdlp_result(info: dict, url: str) -> dict:
    formats = []
    seen = set()
    for f in info.get("formats") or []:
        if f.get("vcodec") in ("none", None, ""):
            continue
        if not f.get("height"):
            continue
        if "m3u8" in str(f.get("protocol") or ""):
            continue
        fid = str(f.get("format_id") or "")
        key = (fid, f.get("height"), f.get("ext"))
        if key in seen:
            continue
        seen.add(key)
        size = f.get("filesize") or f.get("filesize_approx") or 0
        if not size and f.get("tbr") and info.get("duration"):
            size = int(f["tbr"] * 1000 * info["duration"] / 8)
        label = f.get("format_note") or f.get("resolution") or f"{f.get('height')}p"
        formats.append({
            "id": fid,
            "label": str(label),
            "ext": f.get("ext") or "mp4",
            "height": int(f.get("height") or 0),
            "width": int(f.get("width") or 0),
            "size": int(size or 0),
            "hasAudio": f.get("acodec") not in ("none", None, ""),
            # 带上真实直链：文案管道（口播转写）依赖 directUrl 下载原片；
            # 下载队列若遇签名过期直链失败，会自动回退 yt-dlp 重新解析。
            "directUrl": str(f.get("url") or ""),
            "source": "yt-dlp",
        })
    formats.sort(key=lambda x: (x["height"], x["size"]), reverse=True)
    base = {
        "id": str(info.get("id") or ""),
        "title": str(info.get("title") or info.get("webpage_url") or url),
        "author": str(info.get("uploader") or info.get("channel") or ""),
        "cover": str(info.get("thumbnail") or ""),
        "duration": int(info.get("duration") or 0),
        "platform": platform_for(url),
        "webpageUrl": str(info.get("webpage_url") or url),
    }
    imgs = _extract_image_urls(info.get("images") or [])
    if imgs and not formats:
        return _image_note_result(base, imgs, "yt-dlp")
    return {**base, "kind": "视频", "images": [], "formats": formats[:24]}


_URL_BREAK = set(" \t\r\n\"'`<>[]{}|\\")


def _cut_url(text: str, start: int) -> str:
    """从 start 起截取到空白、中文字符或常见分隔符为止。"""
    end = start
    while end < len(text):
        ch = text[end]
        if ch.isspace() or ord(ch) > 127 or ch in _URL_BREAK:
            break
        end += 1
    return text[start:end].rstrip(".,;:!?)>]}'")


def extract_url(raw: str) -> str:
    """从整段分享文案 / 口令 / 纯链接中自动提取视频链接。

    支持：抖音分享口令、小红书分享文案、B站/快手分享文本、无 https 前缀的裸域名。
    """
    text = html.unescape((raw or "").strip()).replace("＆", "&")
    if not text:
        raise RuntimeError("请先粘贴分享文案或视频链接。")

    candidates: list[str] = []
    for m in re.finditer(r"https?://", text, re.I):
        u = _cut_url(text, m.start())
        if len(u) > 12:
            candidates.append(u)
    # 无协议头的裸域名（www.douyin.com、v.douyin.com、xhslink.com、b23.tv 等）
    for m in re.finditer(
        r"(?<![A-Za-z0-9./_-])(?:[A-Za-z0-9-]+\.)+(?:com|cn|tv|link|net|org|me|io|co|top|vip|app|cc|xyz)(?::\d+)?(?:/[^\s]*)?",
        text, re.I,
    ):
        u = _cut_url(text, m.start())
        if len(u) > 8 and not u.lower().startswith("http"):
            candidates.append("https://" + u)

    if not candidates:
        raise RuntimeError("未从文本中识别到有效链接，请复制包含网址的完整分享文案。")
    # 优先命中已知视频平台，否则取第一条带协议的链接
    for u in candidates:
        if platform_for(u) != "web":
            return _decode_share_url(u)
    return _decode_share_url(candidates[0])


def _decode_share_url(u: str) -> str:
    """App 分享出来的链接有时整段被 URL 编码（? → %3F、& → %26、= → %3D），
    原样请求会得到坏路径。识别到这类特征就还原一次。"""
    if re.search(r"%3F|%26|%253F|%2526", u, re.I):
        try:
            d = urllib.parse.unquote(u)
            if d != u and "://" in d:
                return d
        except Exception:
            pass
    return u


def _parse_wx(url: str) -> dict:
    """视频号图文链接：抓取页面 meta / JSON 中的图片组，统一按图文笔记入库。"""
    req = urllib.request.Request(url, headers={
        "User-Agent": UA_MOBILE,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9",
    })
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            page = r.read().decode("utf-8", errors="replace")
    except Exception as e:
        raise RuntimeError(f"视频号页面读取失败：{str(e)[-160:]}")
    imgs: list[str] = []
    for m in re.finditer(r'<meta[^>]+(?:property|name)=["\'](?:og:image(?::url)?|twitter:image)["\'][^>]+content=["\']([^"\']+)', page, re.I):
        u = m.group(1).replace("&amp;", "&")
        if u.startswith("http") and u not in imgs:
            imgs.append(u)
    for m in re.finditer(r'https?://[^"\'<>\\ ]+?\.(?:jpg|jpeg|png|webp)(?:\?[^"\'<>\\ ]*)?', page, re.I):
        u = m.group(0).replace("&amp;", "&")
        if u not in imgs:
            imgs.append(u)
    if not imgs:
        raise RuntimeError("未从视频号页面取到图文原图；请确认这是公开图文链接，或使用「视频号」工作区下载浏览记录中的视频")
    title = ""
    m = re.search(r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)', page, re.I)
    if m:
        title = m.group(1).strip()[:80]
    base = {
        "id": re.sub(r"\W+", "", url)[-32:],
        "title": title or "视频号图文",
        "author": "",
        "cover": imgs[0],
        "platform": "weixin",
        "webpageUrl": url,
    }
    return _image_note_result(base, imgs[:20], "视频号页面")


def _dedupe_formats(formats: list[dict]) -> list[dict]:
    """合并相同清晰度的画质选项：只保留一档，避免同分辨率刷屏。"""
    if len(formats) <= 1:
        return formats
    best: dict[tuple, dict] = {}
    order: list[tuple] = []
    for f in formats:
        h = int(f.get("height") or 0)
        w = int(f.get("width") or 0)
        ext = str(f.get("ext") or "mp4").lower()
        # 无分辨率元数据的多档地址视为同一档（例如快手多条 mainMvUrls）
        key = (h, w, ext) if h else ("unknown", ext)
        cur = best.get(key)
        if cur is None:
            best[key] = dict(f)
            order.append(key)
        else:
            # 同档优先体积大、带音频、且有明确标注的
            rank = lambda x: (int(x.get("size") or 0), 1 if x.get("hasAudio") else 0,
                              1 if x.get("height") else 0, 1 if str(x.get("label") or "").strip() not in ("", "默认画质") else 0)
            if rank(f) > rank(cur):
                merged = dict(f)
                if not merged.get("label") and cur.get("label"):
                    merged["label"] = cur["label"]
                best[key] = merged
    out = [best[k] for k in order]
    # 多档被合并成一档时标为「无水印原画」，语义更明确
    if len(out) == 1 and len(formats) > 1 and not int(out[0].get("height") or 0):
        out[0]["label"] = "无水印原画"
    return out


def parse(url: str) -> dict:
    url = extract_url(url)
    plat = platform_for(url)
    if plat == "douyin":
        r = _parse_douyin(url)
    elif plat == "xhs":
        r = _parse_xhs(url)
    elif plat == "kuaishou":
        r = _parse_kuaishou(url)
    elif plat == "bilibili":
        r = _parse_bilibili(url)
    elif plat == "weixin":
        r = _parse_wx(url)
    else:
        r = _ytdlp_result(_ytdlp_info(url), url)
    if r.get("formats"):
        r["formats"] = _dedupe_formats(r["formats"])
    return r


# ---------------------------------------------------------------------------
# 下载调度
# ---------------------------------------------------------------------------

def cancel(task_id: str):
    with _lock:
        _cancel.add(task_id)
        proc = _running.get(task_id)
    if proc and proc.poll() is None:
        try:
            proc.terminate()
        except Exception:
            pass


def _safe_name(name: str, maxlen: int = 80) -> str:
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name or "video").strip()
    return (name[:maxlen] or "video")


def _download_images(images: list[str], out_dir: Path, title: str, plat: str, page_url: str,
                     started: float, task_id: str, emit) -> dict:
    """下载图文笔记的全部原图与配文，落盘到素材目录，供素材库「图文」分类索引。"""
    referer = {
        "douyin": "https://www.douyin.com/",
        "kuaishou": "https://www.kuaishou.com/",
        "xhs": "https://www.xiaohongshu.com/",
        "weixin": "https://channels.weixin.qq.com/",
    }.get(plat, "https://www.bilibili.com/")
    ext_by_type = {"image/jpeg": ".jpg", "image/jpg": ".jpg", "image/png": ".png",
                   "image/webp": ".webp", "image/gif": ".gif", "image/avif": ".avif"}
    files: list[str] = []
    total = 0
    stamp = str(int(started * 1000))
    for i, u in enumerate(images, 1):
        if task_id in _cancel:
            return {"ok": False, "error": "已取消"}
        try:
            req = urllib.request.Request(u, headers={
                "User-Agent": UA_MOBILE if plat == "kuaishou" else UA,
                "Referer": referer, "Accept": "image/avif,image/webp,image/*,*/*;q=0.8",
            })
            with urllib.request.urlopen(req, timeout=40) as resp:
                ct = (resp.headers.get("Content-Type") or "").split(";")[0].lower()
                ext = ext_by_type.get(ct) or (".png" if "png" in ct else ".jpg")
                data = resp.read()
            fp = out_dir / f"{title}_{stamp}_{i:02d}{ext}"
            fp.write_bytes(data)
            files.append(str(fp))
            total += len(data)
            emit({"id": task_id, "percent": round(i * 95 / len(images), 1),
                  "bytes": total, "total": 0, "speed": "", "detail": f"已保存第 {i}/{len(images)} 张原图"})
        except Exception as e:
            if not files:
                return {"ok": False, "error": f"图文原图下载失败：{str(e)[-160:]}"}
    if not files:
        return {"ok": False, "error": "未获取到可下载的原图"}
    note = out_dir / f"{title}_{stamp}_配文.txt"
    try:
        note.write_text(f"标题：{title}\n来源：{page_url}\n原图：{len(files)} 张\n", encoding="utf-8")
    except Exception:
        pass
    emit({"id": task_id, "percent": 100, "bytes": total, "total": total, "speed": ""})
    return {"ok": True, "file": files[0], "files": files, "size": total,
            "seconds": round(time.time() - started, 1)}


def download(task: dict, emit) -> dict:
    """task: {id,url,title,formatId,directUrl,label,source}; emit(progress_dict)"""
    task_id = str(task["id"])
    out_dir = Path(settings()["dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    url = task["url"]
    direct = task.get("directUrl") or ""
    plat = platform_for(url)
    title = _safe_name(task.get("title") or "video")
    started = time.time()

    with _lock:
        _cancel.discard(task_id)

    images = [u for u in (task.get("images") or []) if isinstance(u, str) and u.startswith("http")]
    if images or (task.get("kind") == "图文" and direct.startswith("http")):
        return _download_images(images or [direct], out_dir, title, plat, url, started, task_id, emit)

    if direct:
        ext = ".mp4"
        target = out_dir / f"{title}_{int(started)}{ext}"
        tmp = target.with_suffix(".part")
        try:
            referer = {
                "douyin": "https://www.douyin.com/",
                "kuaishou": "https://www.kuaishou.com/",
                "xhs": "https://www.xiaohongshu.com/",
                "weixin": "https://channels.weixin.qq.com/",
            }.get(plat, "https://www.bilibili.com/")
            req = urllib.request.Request(direct, headers={
                "User-Agent": UA_MOBILE if plat == "kuaishou" else UA,
                "Referer": referer,
            })
            with urllib.request.urlopen(req, timeout=40) as resp, open(tmp, "wb") as fh:
                total = int(resp.headers.get("Content-Length") or 0)
                done = 0
                last = 0
                while True:
                    if task_id in _cancel:
                        raise InterruptedError("已取消")
                    chunk = resp.read(1048576)
                    if not chunk:
                        break
                    fh.write(chunk)
                    done += len(chunk)
                    now = time.time()
                    if now - last > 0.25:
                        last = now
                        speed = done / max(0.1, now - started)
                        emit({"id": task_id, "percent": round(done * 100 / total, 1) if total else 0,
                              "bytes": done, "total": total, "speed": f"{speed/1048576:.1f} MB/s"})
            tmp.replace(target)
            size = target.stat().st_size
            emit({"id": task_id, "percent": 100, "bytes": size, "total": size, "speed": ""})
            return {"ok": True, "file": str(target), "size": size, "seconds": round(time.time() - started, 1)}
        except InterruptedError:
            tmp.unlink(missing_ok=True)
            return {"ok": False, "error": "已取消"}
        except Exception as exc:
            # 直链失效（签名过期、风控 403 等）→ 回退 yt-dlp 重新解析下载
            tmp.unlink(missing_ok=True)
            emit({"id": task_id, "percent": 0, "bytes": 0, "total": 0, "speed": "",
                  "note": "直链失效，回退 yt-dlp 重新解析…"})

    # yt-dlp 下载（videdown 的 format 选择器）
    fid = task.get("formatId") or "best"
    selector = f"{fid}+bestaudio[ext=m4a]/bestaudio/best" if fid != "best" else "bestvideo+bestaudio/best"
    template = str(out_dir / f"{title}.%(ext)s")
    cmd = [
        str(ytdlp()), "-f", selector, "-o", template, "--newline", "--no-playlist",
        "--no-check-certificates", "--encoding", "utf-8",
        "--merge-output-format", "mp4", "--ffmpeg-location", str(ffmpeg()),
        "--user-agent", UA,
        # 并发分片 + HTTP Range 分块，解决 B站/DASH/HLS 等平台单连接限速
        "--concurrent-fragments", "8", "--http-chunk-size", "10M",
        "--fragment-retries", "3", "--retries", "3", "--socket-timeout", "20",
    ]
    if plat == "youtube":
        cmd += ["--js-runtimes", f"node:{RUNTIME / 'node.exe'}"]
    cmd.append(url)
    with_cookie = list(cmd)
    if plat != "web":
        _apply_cookie(with_cookie, url)
    has_cookie = any("--cookies" in a for a in with_cookie)
    runs = [with_cookie, cmd] if has_cookie else [cmd]

    code = 1
    errors: list[str] = []
    for ri, run_cmd in enumerate(runs):
        proc = None
        for attempt in range(4):
            proc = subprocess.Popen(
                run_cmd, cwd=str(RUNTIME), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
                creationflags=CREATE_NO_WINDOW,
            )
            time.sleep(0.08)
            if proc.poll() == 5:
                try:
                    proc.stdout.close()
                except Exception:
                    pass
                time.sleep(0.15 * (attempt + 1))
                continue
            break
        with _lock:
            _running[task_id] = proc
        errors = []
        try:
            for line in proc.stdout or []:
                line = line.strip()
                if not line:
                    continue
                m = re.search(r"\[download\]\s+(\d+(?:\.\d+)?)%", line)
                if m:
                    sp = re.search(r"at\s+([0-9.]+\s*[KMG]?i?B/s)", line)
                    emit({"id": task_id, "percent": float(m.group(1)),
                          "speed": sp.group(1) if sp else "", "detail": line[-160:]})
                elif "[download]" in line or "ERROR" in line.upper():
                    errors.append(line[-220:])
                    if len(errors) > 12:
                        errors.pop(0)
            code = proc.wait(timeout=3600)
            if task_id in _cancel:
                return {"ok": False, "error": "已取消"}
            if code == 0:
                break
            # yt-dlp issue #10927：浏览器 Cookie 被 DPAPI/App-Bound 锁定时，自动匿名重试
            joined = " ".join(errors).lower()
            if ri == 0 and has_cookie and any(k in joined for k in ("dpapi", "cookie", "decrypt", "app-bound")):
                emit({"id": task_id, "percent": 0, "speed": "", "note": "浏览器 Cookie 读取受限，改用匿名下载重试…"})
                continue
            break
        except Exception as exc:
            return {"ok": False, "error": str(exc)[-400:]}
        finally:
            with _lock:
                _running.pop(task_id, None)
    if code != 0:
        return {"ok": False, "error": "\n".join(errors[-6:]) or f"下载失败（退出码 {code}）"}
    with _lock:
        _cancel.discard(task_id)

    # 找到本次生成的文件（按修改时间）
    files = [p for p in out_dir.iterdir() if p.is_file() and p.stat().st_mtime >= started - 2
             and p.suffix.lower() in (".mp4", ".mkv", ".webm", ".flv", ".m4a", ".mp3")]
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        return {"ok": False, "error": "下载结束但未找到输出文件。"}
    target = files[0]
    emit({"id": task_id, "percent": 100, "speed": ""})
    return {"ok": True, "file": str(target), "size": target.stat().st_size,
            "seconds": round(time.time() - started, 1)}
