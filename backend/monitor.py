"""对标账号订阅 + 定时增量采集（仅抖音 / 小红书，登录态 + 浏览器原生签名 + 滚动分页）。

2026 年实测结论：
- 小红书匿名访问用户主页会被 302 到 /login；游客态 Cookie 调用
  /api/sns/web/v1/user_posted 返回 HTTP 461 或 {"data":{}}；纯 Python 签名
  （xhshow 等）返回 406 {"code":-1}。可行路径是「已登录 Cookie + 真实浏览器
  页面自身 JS 签名并滚动分页」，与 XHS-Downloader / xhs-studio / RSSHub 一致。
- 抖音 /aweme/v1/web/aweme/post/ 首屏仅给少量作品，滚动触发 max_cursor 分页
  才能取全；未登录时弹登录二维码。

因此本模块提供应用内「扫码登录」入口：后台启动屏幕外隐藏 Edge，通过 CDP
读取站点真实登录二维码返回前端弹窗，用户在应用内用 App 扫码一次即可自动保存
登录态（全程不弹出独立浏览器窗口）；采集时在反检测 Edge 内注入该登录态，
由页面自身签名调用官方 Web API，边滚动边捕获所有分页 JSON，并实时写进度文件。
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path

from backend import guanliu as g

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "monitor"
DATA.mkdir(parents=True, exist_ok=True)
ACC_FILE = DATA / "accounts.json"
SEEN_FILE = DATA / "seen.json"
ITEM_FILE = DATA / "items.json"
CONF_FILE = DATA / "config.json"
PROGRESS_FILE = DATA / "progress.json"
LOGIN_PID_FILE = DATA / "login.pid"
LOGIN_PORT_FILE = DATA / "login.port"
LOGIN_PLAT_FILE = DATA / "login.plat"
LOGIN_PROFILE = ROOT / "data" / "acct-profile"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_LOCK = threading.RLock()
ALLOWED = ("douyin",)  # 小红书采集订阅已下线：匿名短链还原不稳定，仅保留抖音
DEFAULT_LIMIT = 60


class LoginRequired(RuntimeError):
    """需要用户在应用内完成一次扫码登录。"""


def _read(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else default
    except Exception:
        return default


def _write(path: Path, obj):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass


def _accounts() -> list[dict]:
    return _read(ACC_FILE, [])


def _seen() -> dict:
    return _read(SEEN_FILE, {})


def _items() -> list[dict]:
    return _read(ITEM_FILE, [])


def _config() -> dict:
    return {"auto": True, "intervalMin": 60, **(_read(CONF_FILE, {}) or {})}


def _progress(phase: str = "", current: int = 0, total: int = 0,
              found: int = 0, added: int = 0, account: str = "",
              detail: str = "", running: bool = True) -> dict:
    obj = {
        "ok": True, "running": running, "phase": phase,
        "current": current, "total": total, "found": found, "added": added,
        "percent": min(100, int(round(current * 100 / total))) if total else (100 if not running else 0),
        "account": account, "detail": detail, "updated": int(time.time() * 1000),
    }
    _write(PROGRESS_FILE, obj)
    return obj


def monitor_progress() -> dict:
    p = _read(PROGRESS_FILE, {}) or {}
    if not p:
        return {"ok": True, "running": False, "phase": "", "current": 0, "total": 0,
                "found": 0, "added": 0, "percent": 0, "account": "", "detail": ""}
    if p.get("running") and int(time.time() * 1000) - int(p.get("updated") or 0) > 300000:
        p["running"] = False
    return p


def _infer_platform(url: str) -> str:
    u = (url or "").lower()
    if "douyin.com" in u or "iesdouyin" in u:
        return "douyin"
    if "xiaohongshu.com" in u or "xhslink.com" in u or "rednote.com" in u:
        return "xhs"
    return "web"


def _normalize_account_url(url: str) -> str:
    """把抖音 / 小红书各类分享链接归一为主页 URL。

    小红书必须保留 xsec_token / xsec_source（访问令牌，丢失会被 461 拒绝）；
    抖音剥离视频 vid 等冗余参数，只保留干净的 /user/<sec_uid>。
    """
    u = str(url or "").strip()
    if not u:
        return u
    try:
        sp = urllib.parse.urlsplit(u)
        host = (sp.hostname or "").lower()
        parts = [p for p in sp.path.split("/") if p]
        qs = urllib.parse.parse_qs(sp.query or "")
        if "douyin.com" in host or "iesdouyin.com" in host:
            sec_uid = ""
            for idx, p in enumerate(parts):
                if p == "user" and idx + 1 < len(parts):
                    sec_uid = parts[idx + 1]
                    break
                if p == "share" and idx + 2 < len(parts) and parts[idx + 1] == "user":
                    sec_uid = parts[idx + 2]
                    break
            if not sec_uid:
                sec_uid = (qs.get("sec_uid") or qs.get("secUid") or qs.get("mid") or [""])[0]
            if sec_uid:
                return f"https://www.douyin.com/user/{urllib.parse.quote(sec_uid, safe='_-')}"
            return u
        if "xiaohongshu.com" in host or "rednote.com" in host:
            uid = ""
            for idx, p in enumerate(parts):
                if p == "user" and idx + 2 < len(parts) and parts[idx + 1] == "profile":
                    uid = parts[idx + 2]
                    break
            if not uid:
                uid = (qs.get("user_id") or [""])[0]
            if uid:
                keep = {k: v[0] for k, v in qs.items()
                        if k in ("xsec_token", "xsec_source", "xsec_appid", "source", "exSource") and v and v[0]}
                clean = f"https://www.xiaohongshu.com/user/profile/{urllib.parse.quote(uid, safe='')}"
                return clean + ("?" + urllib.parse.urlencode(keep) if keep else "")
    except Exception:
        pass
    return u


def _status_msg(hits: list[dict], keys: tuple[str, ...] = ("status_msg", "msg", "message")) -> str:
    bad = []
    for h in hits:
        d = h.get("data") or {}
        for k in keys:
            v = d.get(k)
            if isinstance(v, str) and v.strip() and v.strip().lower() not in ("success", "ok", "suc!"):
                bad.append(v.strip())
    return "；".join(dict.fromkeys(bad))[:140]


def _cookie_keys(text: str) -> list[str]:
    return [kv.split("=", 1)[0].strip() for kv in (text or "").split(";") if "=" in kv]


# 对标订阅专用 Cookie 仓库：与链接下载/提取文案的手动 Cookie 完全隔离。
# 订阅扫码登录只写这里，绝不污染解析链路；解析链路也不会读取这里的登录态。
MONITOR_COOKIE_DIR = g.DATA / "monitor" / "cookies"


def _monitor_cookie_file(plat: str) -> Path:
    return MONITOR_COOKIE_DIR / f"{plat}.txt"


def _monitor_cookie_text(plat: str) -> str:
    f = _monitor_cookie_file(plat)
    if not f.is_file():
        return ""
    try:
        return " ".join(f.read_text(encoding="utf-8").split())
    except Exception:
        return ""


def _save_monitor_cookie(plat: str, text: str) -> None:
    text = " ".join((text or "").split())
    if not text:
        _monitor_cookie_file(plat).unlink(missing_ok=True)
        return
    MONITOR_COOKIE_DIR.mkdir(parents=True, exist_ok=True)
    pairs = []
    for part in text.split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            k, v = k.strip(), v.strip()
            if k and v and " " not in k:
                pairs.append(f"{k}={v}")
    _monitor_cookie_file(plat).write_text("; ".join(pairs), encoding="utf-8")


def _logged_in(plat: str, ck: str = "") -> bool:
    """区分游客态与真实登录态。

    小红书游客 activate 接口下发的 web_session 固定以 0300 开头（长约 38 字符），
    真实登录会话为其它前缀且更长；抖音登录关键 Cookie 为 sessionid / sid_tt。
    """
    ck = ck or _monitor_cookie_text(plat)
    pairs = {}
    for kv in ck.split(";"):
        if "=" in kv:
            k, v = kv.split("=", 1)
            pairs[k.strip()] = v.strip()
    if plat == "xhs":
        ws = pairs.get("web_session", "")
        return len(ws) > 38 and not ws.startswith("0300")
    if plat == "douyin":
        return any(len(pairs.get(k, "")) > 10 for k in ("sessionid", "sessionid_ss", "sid_tt"))
    return False


def _quality_of_height(height: int, width: int = 0, bitrate: int = 0) -> tuple[str, str]:
    """由真实宽高/码率给出清晰度档位与分辨率字符串（字段可能是 str/float/None，需容错）。"""
    try:
        h = int(height or 0)
    except (TypeError, ValueError):
        h = 0
    try:
        w = int(width or 0)
    except (TypeError, ValueError):
        w = 0
    try:
        br = int(bitrate or 0)
    except (TypeError, ValueError):
        br = 0
    if h > 0:
        # 常见平台把 1080 记为 1080，个别按短边或编码块取整，归一到标准档位
        gear = 2160 if h >= 2000 else 1440 if h >= 1300 else 1080 if h >= 950 else \
            720 if h >= 650 else 540 if h >= 480 else 480 if h >= 360 else 360 if h >= 240 else h
        quality = f"{gear}p"
    elif br >= 4_000_000:
        quality = "1080p"
    elif br >= 2_000_000:
        quality = "720p"
    elif br >= 800_000:
        quality = "480p"
    elif br > 0:
        quality = "360p"
    else:
        quality = ""
    resolution = f"{w}x{h}" if (w > 0 and h > 0) else ""
    return quality, resolution


def _douyin_video_quality(video: dict) -> tuple[str, str]:
    video = video or {}
    play = video.get("play_addr") or video.get("download_addr") or {}
    play = play if isinstance(play, dict) else {}
    heights = [int(x) for x in (play.get("height_list") or []) if str(x).isdigit()]
    widths = [int(x) for x in (play.get("width_list") or []) if str(x).isdigit()]
    h = max(heights) if heights else int(video.get("height") or play.get("height") or 0)
    w = 0
    if h and heights:
        idx = heights.index(h)
        w = widths[idx] if idx < len(widths) else (widths[0] if widths else 0)
    if not w:
        w = int(video.get("width") or play.get("width") or 0)
    # 抖音 aweme 接口的 video.bit_rate 是清晰度列表（[{bit_rate: ...}, ...]），
    # 直接当整数比较会 TypeError，导致整条 _take 静默失败、API 采集路径永远空手而归
    br = video.get("bit_rate")
    if isinstance(br, list):
        brs = []
        for it in br:
            if isinstance(it, dict):
                try:
                    brs.append(int(it.get("bit_rate") or 0))
                except (TypeError, ValueError):
                    pass
        br = max(brs) if brs else 0
    return _quality_of_height(h, w, br)


def _xhs_video_quality(card: dict) -> tuple[str, str]:
    card = card or {}
    typ = str(card.get("type") or "")
    if typ == "normal":
        return "图文", ""
    video = card.get("video") or {}
    media = video.get("media") or {}
    stream = media.get("stream") or {}
    best_h, best_w = 0, 0
    for key in ("h264", "av1", "hevc", "h265"):
        arr = stream.get(key) or []
        if not isinstance(arr, list):
            continue
        for it in arr:
            if not isinstance(it, dict):
                continue
            h = int(it.get("height") or 0)
            if h > best_h:
                best_h = h
                best_w = int(it.get("width") or 0)
    if not best_h:
        best_h = int(video.get("height") or 0)
        best_w = int(video.get("width") or 0)
    return _quality_of_height(best_h, best_w)


def _require_login(plat: str, ck: str = "") -> None:
    label = "小红书" if plat == "xhs" else "抖音"
    if not ck:
        raise LoginRequired(f"{label}尚未配置登录态：请点「扫码登录{label}」在应用内用 App 扫码，"
                            f"登录成功后自动保存，再点采集")
    if not _logged_in(plat, ck):
        need = "非 0300 游客态的 web_session" if plat == "xhs" else "sessionid / sid_tt"
        raise LoginRequired(f"{label}当前是游客态 Cookie（缺少 {need}）："
                            f"请点「扫码登录{label}」登录后重新采集")


_DY_DOM_JS = r"""
(maxVideos) => {
  const cleanText = (value) => (value || "").replace(/\s+/g, " ").trim();
  const looksLikeCount = (value) => /^[\d.,]+(?:\s*[万wW])?$/.test(cleanText(value));
  const pickCountFromNode = (node) => {
    if (!node) return "";
    const ownText = cleanText(node.innerText || node.textContent || "");
    if (looksLikeCount(ownText)) return ownText;
    const divs = Array.from(node.querySelectorAll("div")).map(div => cleanText(div.innerText || div.textContent || ""));
    const secondDiv = divs[1] || "";
    if (looksLikeCount(secondDiv)) return secondDiv;
    const firstCount = divs.find(looksLikeCount);
    if (firstCount) return firstCount;
    let parent = node.parentElement;
    for (let depth = 0; parent && depth < 4; depth += 1, parent = parent.parentElement) {
      const siblingDivs = Array.from(parent.children)
        .filter(child => child.tagName === "DIV")
        .map(div => cleanText(div.innerText || div.textContent || ""));
      const siblingSecondDiv = siblingDivs[1] || "";
      if (looksLikeCount(siblingSecondDiv)) return siblingSecondDiv;
      const siblingCount = siblingDivs.find(looksLikeCount);
      if (siblingCount) return siblingCount;
    }
    return "";
  };
  const statText = (e2e) => pickCountFromNode(document.querySelector('[data-e2e="' + e2e + '"]'));
  const profileStats = {
    following: statText("user-info-follow"),
    fans: statText("user-info-fans"),
    receivedLikes: statText("user-info-like"),
  };
  const imgs = Array.from(document.images).map(img => img.src).filter(Boolean);
  const avatarNode = document.querySelector('[data-e2e="live-avatar"] img');
  const avatar = avatarNode ? avatarNode.src : (imgs.find(src => /aweme-avatar|avatar/.test(src)) || "");
  const h1 = document.querySelector("h1") ? (document.querySelector("h1").innerText || "") : "";
  const anchors = Array.from(document.querySelectorAll("a[href]"));
  const videos = [];
  const seen = new Set();
  const normalizeHref = (href) => {
    try { const url = new URL(href); url.search = ""; url.hash = ""; return url.toString(); }
    catch (_) { return (href || "").split("?")[0].split("#")[0]; }
  };
  const isCountText = (value) => /^[\d.,]+\s*[万wW]?$/.test((value || "").trim());
  const isRecommendHref = (href) => {
    try { const url = new URL(href); const source = url.searchParams.get("source") || ""; return /Baiduspider/i.test(source); }
    catch (_) { return /source=Baiduspider/i.test(href || ""); }
  };
  const isNoiseText = (value) => {
    const text = cleanText(value);
    if (!text) return true;
    if (isCountText(text)) return true;
    if (/^(赞|点赞|评论|分享|收藏|置顶|作品|喜欢|合集|打开|播放|更多)$/.test(text)) return true;
    if (/^打开|^播放|^更多/.test(text)) return true;
    return false;
  };
  const pickTitle = (card, a, img) => {
    const attrs = [
      img && img.getAttribute("alt"), img && img.getAttribute("aria-label"), img && img.getAttribute("title"),
      a.getAttribute("aria-label"), a.getAttribute("title"),
    ].map(cleanText).filter(Boolean);
    for (const value of attrs) {
      if (!isCountText(value) && !/^打开/.test(value) && value.length > 1) return value;
    }
    const candidates = Array.from(card.querySelectorAll("[title], [aria-label], span, p, div"))
      .flatMap((node) => [node.getAttribute("title"), node.getAttribute("aria-label"), node.innerText, node.textContent])
      .map(cleanText).filter(Boolean);
    for (const value of candidates) {
      if (isNoiseText(value)) continue;
      if (value.length > 260) continue;
      if (value.length > 1) return value;
    }
    const lines = (card.innerText || a.innerText || "").split(/\n|\r/).map(cleanText).filter(Boolean);
    for (const line of lines) {
      if (!isNoiseText(line) && line.length > 1 && line.length <= 260) return line;
    }
    return "";
  };
  for (const a of anchors) {
    const rawHref = a.href || "";
    if (isRecommendHref(rawHref)) continue;
    const href = normalizeHref(rawHref);
    if (!/douyin\.com\/(video|note)\//.test(href)) continue;
    if (seen.has(href)) continue;
    seen.add(href);
    const card = a.closest("li, div") || a;
    const img = card.querySelector("img");
    const itemText = (card.innerText || a.innerText || "").trim();
    const lines = itemText.split("\n").map(s => s.trim()).filter(Boolean);
    const likeCount = lines.find(isCountText) || "";
    const pickedTitle = pickTitle(card, a, img);
    if (!pickedTitle || /^热门/.test(pickedTitle)) continue;
    videos.push({ video_url: href, title: pickedTitle, cover_url: img ? img.src : "", like_count: likeCount, raw_text: itemText.slice(0, 500) });
    if (videos.length >= maxVideos) break;
  }
  return {
    text: document.body ? (document.body.innerText || "").slice(0, 6000) : "",
    title: document.title || "", h1: h1, avatar: avatar, profileStats: profileStats, videos: videos,
  };
}
"""

_XHS_DOM_JS = r"""
(maxVideos) => {
  const clean = (v) => (v || "").replace(/\s+/g, " ").trim();
  const isCount = (v) => /^[\d.,]+\s*[万wW]?$/.test(clean(v));
  const notes = [];
  const seen = new Set();
  const anchors = Array.from(document.querySelectorAll('a[href*="/explore/"], a[href*="/discovery/item/"]'));
  for (const a of anchors) {
    let path = "";
    try { path = new URL(a.href, location.href).pathname; } catch (_) { path = a.getAttribute("href") || ""; }
    const m = path.match(/\/(?:explore|discovery\/item)\/([0-9a-zA-Z]+)/);
    if (!m) continue;
    if (seen.has(m[1])) continue;
    seen.add(m[1]);
    const card = a.closest("section, li") || a;
    const img = card.querySelector("img");
    const lines = (card.innerText || a.innerText || "").split(/\n|\r/).map(clean).filter(Boolean);
    const title = clean(a.getAttribute("title") || (img && (img.getAttribute("alt") || img.getAttribute("title"))) || "")
      || lines.find(x => x.length > 1 && !isCount(x) && !/^(赞|点赞|收藏|评论|分享|置顶)$/.test(x)) || "";
    const like = lines.find(isCount) || "";
    notes.push({ note_id: m[1], url: location.origin + path, title: title, cover_url: img ? img.src : "",
      like_count: like, raw_text: (card.innerText || "").trim().slice(0, 500) });
    if (notes.length >= maxVideos) break;
  }
  const nameNode = document.querySelector(".user-name, .user-info .name, .user-info .user-name, h1");
  const avatarNode = document.querySelector(".user-info img, .avatar img, .avatar-wrapper img");
  return {
    text: document.body ? (document.body.innerText || "").slice(0, 6000) : "",
    title: document.title || "", h1: nameNode ? (nameNode.innerText || "") : (document.title || "").split("-")[0],
    avatar: avatarNode ? avatarNode.src : "", notes: notes,
  };
}
"""

_DISMISS_JS = r"""(() => {
  document.querySelectorAll('#login-panel-new, [id^="login-full-panel-"]').forEach(n => { try { n.remove(); } catch (e) {} });
  try { document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', keyCode: 27, which: 27, bubbles: true })); } catch (e) {}
  return true;
})()"""


def _parse_cn_count(raw) -> int:
    """把「1.2万」「3.4w」「1,234」折算成整数。"""
    s = str(raw or "").strip().replace(",", "")
    m = re.match(r"^([\d.]+)\s*([万wW])?$", s)
    if not m:
        return 0
    try:
        n = float(m.group(1))
    except Exception:
        return 0
    return int(round(n * 10000)) if m.group(2) else int(round(n))


def _eval_js(ws, expr: str):
    r = ws.call("Runtime.evaluate", {"expression": expr, "returnByValue": True, "awaitPromise": True})
    if r.get("exceptionDetails"):
        return None
    return ((r.get("result") or {}).get("value"))


_SHORT_HOSTS = ("xhslink.com", "v.douyin.com", "iesdouyin.com")


def _resolve_share_url(url: str) -> str:
    """分享短链 → 真实链接（最多 4 跳）。

    xhslink.com/o/… 这类笔记短链在匿名访问下可能被 302 到平台首页，
    解析结果会如实返回首页地址，由上层「主页守卫」给出明确提示。
    """
    cur = str(url or "").strip()
    for _ in range(4):
        try:
            host = urllib.parse.urlparse(cur).netloc.lower()
        except Exception:
            return cur
        if not host or not any(h in host for h in _SHORT_HOSTS):
            return cur
        try:
            req = urllib.request.Request(cur, headers={
                "User-Agent": g.UA, "Accept-Language": "zh-CN,zh;q=0.9"})
            with urllib.request.urlopen(req, timeout=10) as r:
                final = r.geturl() or cur
        except urllib.error.HTTPError as e:
            loc = e.headers.get("Location") if e.code in (301, 302, 303, 307, 308) else ""
            if not loc:
                return cur
            final = urllib.parse.urljoin(cur, loc)
        except Exception:
            return cur
        if final == cur:
            return cur
        cur = final
    return cur


_NOTE_RE = {
    "xhs": re.compile(r"/(?:explore|discovery/item)/([0-9a-fA-F]+)"),
    "douyin": re.compile(r"/(?:video|note|shortvideo)/(\d+)"),
}
# 作者主页特征（页面守卫：命中才算真主页，防止把首页推荐流误存为账号作品）
_PROFILE_PATH_RE = {
    "xhs": re.compile(r"/user/profile/[\w-]+"),
    "douyin": re.compile(r"/user/[\w-]+"),
}

def _resolved_usable(resolved: str, plat: str) -> bool:
    """短链解析结果是否可用（直接是作者主页或笔记/视频页）。"""
    try:
        path = urllib.parse.urlparse(resolved).path or "/"
    except Exception:
        return False
    return bool((_PROFILE_PATH_RE.get(plat) and _PROFILE_PATH_RE[plat].search(path))
                or (_NOTE_RE.get(plat) and _NOTE_RE[plat].search(path)))


def _pick_scrape_url(url: str, plat: str) -> str:
    """选择用于打开的链接：短链解析成功用解析结果；解析失败（被重定向到首页）
    退回原始链接，让浏览器自行跳转（JS 跳转仍有成功机会）。"""
    resolved = _resolve_share_url(url)
    return resolved if _resolved_usable(resolved, plat) else url


_AUTHOR_JS = """
(() => {
  const sel = ['a[href*="/user/profile/"]', '.author-container a[href]',
               'a[href*="/user/"]', '.username a[href]', 'a.name[href]'];
  for (const s of sel) {
    const a = document.querySelector(s);
    if (a && a.href) return {href: a.href, name: (a.textContent || '').trim().slice(0, 60)};
  }
  return null;
})()
"""


def _cdp_profile_scrape(url: str, plat: str, limit: int = 60, timeout: int = 70,
                        on_count=None, inject: tuple[str, str] | None = None) -> dict:
    """公开主页 DOM 采集（移植 niupTang/douyin 的主页抓取思路，无需登录态）。

    用无头 Chrome 打开账号主页，先移除未登录遮罩，再按轮次滚动页面并由页面
    自身渲染的作品卡片里抽取作品链接 / 标题 / 封面 / 点赞数；返回
    {"profile": {...}, "collected": [...]}。抖音、小红书共用同一套驱动逻辑。
    """
    import tempfile

    out: dict = {"profile": {}, "collected": [], "blocked": ""}
    browser = next((p for p in (g.CHROME_CANDIDATES + g.EDGE_CANDIDATES) if p.is_file()), None)
    if not browser:
        return out
    limit = max(1, int(limit or 60))
    profile = tempfile.mkdtemp(prefix="shiying_prof_")
    cmd = [
        str(browser), "--headless=new", "--disable-gpu", "--no-first-run",
        "--no-default-browser-check", "--disable-extensions", "--disable-sync",
        "--disable-background-networking", "--disable-blink-features=AutomationControlled",
        "--lang=zh-CN", "--window-size=1440,1100",
        "--remote-debugging-port=0", f"--user-data-dir={profile}", "about:blank",
    ]
    proc = None
    ws = None
    try:
        devtools = Path(profile) / "DevToolsActivePort"
        for attempt in range(3):
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
            deadline = time.time() + 8
            while time.time() < deadline and not devtools.is_file():
                if proc.poll() is not None:
                    break
                time.sleep(0.2)
            if devtools.is_file():
                break
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                pass
            shutil.rmtree(profile, ignore_errors=True)
            profile = tempfile.mkdtemp(prefix="shiying_prof_")
            cmd = [c if not c.startswith("--user-data-dir=") else f"--user-data-dir={profile}" for c in cmd]
            devtools = Path(profile) / "DevToolsActivePort"
        if not devtools.is_file():
            return out
        port = devtools.read_text(encoding="utf-8", errors="replace").splitlines()[0]
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5) as r:
            pages = json.load(r)
        target = next((p for p in pages if p.get("type") == "page"), None)
        if not target:
            return out
        ws = g._CDP(target["webSocketDebuggerUrl"], timeout=timeout)
        ws.call("Page.enable")
        ws.call("Runtime.enable")
        ws.call("Network.enable")
        ws.call("Network.setUserAgentOverride", {"userAgent": g.UA})
        try:
            ws.call("Emulation.setLocaleOverride", {"locale": "zh-CN"})
        except Exception:
            pass
        try:
            ws.call("Emulation.setDeviceMetricsOverride",
                    {"width": 1440, "height": 1100, "deviceScaleFactor": 1, "mobile": False})
        except Exception:
            pass
        if inject:
            text, domain = inject
            for kv in text.split(";"):
                if "=" not in kv:
                    continue
                k, v = kv.split("=", 1)
                k, v = k.strip(), v.strip()
                if not k or not v:
                    continue
                try:
                    ws.call("Network.setCookie", {"name": k, "value": v, "domain": domain, "path": "/"})
                except Exception:
                    pass
        ws.call("Page.navigate", {"url": url})
        t0 = time.time()
        while time.time() - t0 < 18:
            time.sleep(0.6)
            try:
                if _eval_js(ws, "document.readyState") == "complete":
                    break
            except Exception:
                pass
        time.sleep(2.2)

        def _cur_path() -> str:
            try:
                cur = str(_eval_js(ws, "location.href") or "")
            except Exception:
                cur = ""
            try:
                return urllib.parse.urlparse(cur).path or "/", cur
            except Exception:
                return "/", cur

        # 笔记/视频页 → 作者主页：用户常贴笔记分享链接，先定位作者再进主页采集
        path, cur_url = _cur_path()
        note_m = _NOTE_RE.get(plat) and _NOTE_RE[plat].search(path)
        if note_m:
            author = None
            try:
                author = _eval_js(ws, _AUTHOR_JS)
            except Exception:
                author = None
            if isinstance(author, dict) and author.get("href"):
                try:
                    ws.call("Page.navigate", {"url": str(author["href"])})
                    t0 = time.time()
                    while time.time() - t0 < 18:
                        time.sleep(0.6)
                        try:
                            if _eval_js(ws, "document.readyState") == "complete":
                                break
                        except Exception:
                            pass
                    time.sleep(2.2)
                    path, cur_url = _cur_path()
                except Exception:
                    pass
            else:
                out["blocked"] = "未能从笔记页定位作者主页（未登录状态下平台可能拦截）；请从 App 作者主页右上角分享里复制链接"
                out["profile"] = {"finalUrl": cur_url}
                return out

        # 主页守卫：最终页面必须真的是账号主页，否则（短链被重定向到首页/登录墙）
        # 绝不把首页推荐流误存为该账号的作品
        if not (_PROFILE_PATH_RE.get(plat) and _PROFILE_PATH_RE[plat].search(path)):
            out["blocked"] = "链接未能打开账号主页（短链被重定向到首页或登录墙）"
            out["profile"] = {"finalUrl": cur_url}
            return out

        js = _DY_DOM_JS if plat == "douyin" else _XHS_DOM_JS
        collected: dict[str, dict] = {}
        last_count = 0
        stagnant = 0
        t0 = time.time()
        while time.time() - t0 < timeout and len(collected) < limit:
            try:
                _eval_js(ws, _DISMISS_JS)
            except Exception:
                pass
            res = None
            try:
                res = _eval_js(ws, f"({js})({limit})")
            except Exception:
                res = None
            if isinstance(res, dict):
                out["profile"] = res
                body = str(res.get("text") or "")
                key = "videos" if plat == "douyin" else "notes"
                items = res.get(key) or []
                if not collected and not items and any(tok in body for tok in ("验证码", "安全验证", "人机验证")):
                    out["blocked"] = "平台触发了安全验证"
                    break
                for v in items:
                    u = str(v.get("video_url") or v.get("url") or "")
                    if not u:
                        continue
                    vk = re.sub(r"[?#].*$", "", u)
                    if vk not in collected:
                        collected[vk] = v
                if on_count:
                    on_count(len(collected))
                if len(collected) >= limit:
                    break
                if len(collected) == last_count:
                    stagnant += 1
                else:
                    stagnant = 0
                if stagnant >= 5 and collected:
                    break
                last_count = len(collected)
            try:
                ws.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": 720, "y": 640})
                ws.call("Input.dispatchMouseEvent", {
                    "type": "mouseWheel", "x": 720, "y": 640,
                    "deltaX": 0, "deltaY": 2600, "pointerType": "mouse",
                })
            except Exception:
                pass
            try:
                _eval_js(ws, "window.scrollBy(0, 2200); document.querySelectorAll('*').forEach(e => {"
                             "try { const s = getComputedStyle(e); if ((s.overflowY === 'auto' || s.overflowY === 'scroll')"
                             " && e.scrollHeight > e.clientHeight + 60) e.scrollTop += 2200; } catch (err) {} }); 1")
            except Exception:
                pass
            time.sleep(1.8)
        out["collected"] = list(collected.values())
        return out
    except Exception:
        return out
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


def _douyin_rows_from_dom(profile: dict, videos: list[dict], limit: int, fallback_url: str = "") -> list[dict]:
    nickname = str(profile.get("h1") or "").strip() or str(profile.get("title") or "").split("-")[0].strip()
    out: list[dict] = []
    seen: set[str] = set()
    for v in videos:
        u = str(v.get("video_url") or "")
        m = re.search(r"/(video|note)/(\d+)", u)
        if not m:
            continue
        kind, vid = m.group(1), m.group(2)
        if vid in seen:
            continue
        seen.add(vid)
        title = re.sub(r"\s+", " ", str(v.get("title") or "")).strip()
        if nickname and title.startswith(nickname):
            title = title[len(nickname):].lstrip("：: ").strip()
        title = title[:200] or f"抖音作品 {vid}"
        out.append({
            "id": vid,
            "title": title,
            "url": f"https://www.douyin.com/{kind}/{vid}",
            "cover": str(v.get("cover_url") or ""),
            "duration": None,
            "published": "",
            "author": nickname,
            "quality": "",
            "resolution": "",
            "likeCount": _parse_cn_count(v.get("like_count")),
            "kind": kind,
        })
        if len(out) >= limit:
            break
    return out


def _xhs_rows_from_dom(profile: dict, notes: list[dict], limit: int) -> list[dict]:
    nickname = str(profile.get("h1") or "").strip() or str(profile.get("title") or "").split("-")[0].strip()
    out: list[dict] = []
    seen: set[str] = set()
    for n in notes:
        nid = str(n.get("note_id") or "").strip()
        if not nid or nid in seen:
            continue
        seen.add(nid)
        raw_url = str(n.get("url") or "")
        url = raw_url if raw_url.startswith("http") else f"https://www.xiaohongshu.com/explore/{nid}"
        title = re.sub(r"\s+", " ", str(n.get("title") or "")).strip()[:200] or f"小红书笔记 {nid}"
        out.append({
            "id": nid,
            "title": title,
            "url": url,
            "cover": str(n.get("cover_url") or ""),
            "duration": None,
            "published": "",
            "author": nickname,
            "quality": "",
            "resolution": "",
            "likeCount": _parse_cn_count(n.get("like_count")),
            "kind": "note",
        })
        if len(out) >= limit:
            break
    return out


def _xhs_state_notes(html: str) -> list[dict]:
    """从主页 SSR window.__INITIAL_STATE__ 提取首屏笔记（登录态下的兜底）。"""
    try:
        m = re.search(r"window\.__INITIAL_STATE__\s*=\s*(\{.*?\})</script>", html or "", re.S)
        if not m:
            return []
        data = json.loads(m.group(1).replace("undefined", "null"))
    except Exception:
        return []
    user = (data.get("user") or {})
    cand = (user.get("notes") or user.get("noteList") or
            ((data.get("user") or {}).get("posted") or {}).get("notes") or [])
    if not isinstance(cand, list):
        return []
    out = []
    for n in cand:
        card = n.get("note_card") or n.get("noteCard") or n
        nid = str(n.get("note_id") or n.get("noteId") or card.get("note_id") or card.get("noteId") or "").strip()
        if nid:
            out.append({"id": nid, "note_card": card})
    return out


def _xhs_user_works(url: str, count: int = DEFAULT_LIMIT, on_count=None) -> list[dict]:
    """小红书主页作品采集：优先公开页 DOM（带 xsec_token 的分享链接可免登录），
    其次登录态接口捕获，最后 SSR 兜底。支持笔记/主页分享短链（自动定位作者主页）。"""
    limit = max(1, int(count or DEFAULT_LIMIT))
    url = _pick_scrape_url(url, "xhs")
    ck = _monitor_cookie_text("xhs")
    res = _cdp_profile_scrape(url, "xhs", limit, timeout=60, on_count=on_count,
                              inject=(ck, ".xiaohongshu.com") if ck else None)
    rows = _xhs_rows_from_dom(res.get("profile") or {}, res.get("collected") or [], limit)
    if rows:
        return rows
    last_err = res.get("blocked") or ""
    if not last_err and ck and _logged_in("xhs", ck):
        try:
            rows = _xhs_user_works_api(url, count, on_count)
            if rows:
                return rows
        except Exception as e:
            last_err = str(e)
    # 匿名 SSR 兜底（部分分享页会带首屏笔记）；仅当 URL 确为主页时才尝试，
    # 避免把首页 __INITIAL_STATE__ 的推荐流误存为该账号作品
    if "/user/profile/" in url:
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": g.UA, **({"Cookie": ck} if ck else {}),
                "Accept-Language": "zh-CN,zh;q=0.9",
            })
            with urllib.request.urlopen(req, timeout=12) as r:
                html = r.read().decode("utf-8", errors="replace")
            rows = _xhs_rows_from_dom({}, [
                {"note_id": n.get("id"), "title": (n.get("note_card") or {}).get("display_title")
                 or (n.get("note_card") or {}).get("title") or "",
                 "cover_url": ((n.get("note_card") or {}).get("cover") or {}).get("url_default", ""),
                 "like_count": ((n.get("note_card") or {}).get("interact_info") or {}).get("liked_count", "")}
                for n in _xhs_state_notes(html)
            ], limit)
            if rows:
                return rows
        except Exception:
            pass
    raise RuntimeError("未能读取小红书主页笔记：小红书笔记/主页链接需带分享 token 才能匿名打开。"
                       "请从小红书 App 进入作者主页 → 右上角分享 → 复制链接，或用电脑浏览器打开主页复制地址栏链接后重试"
                       + (f"（{last_err[:90]}）" if last_err else ""))


def _xhs_user_works_api(url: str, count: int = DEFAULT_LIMIT, on_count=None) -> list[dict]:
    """已登录 Cookie + 浏览器原生签名，滚动捕获 /api/sns/web/v1/user_posted 全部分页。"""
    ck = _monitor_cookie_text("xhs")
    _require_login("xhs", ck)
    limit = max(1, int(count or DEFAULT_LIMIT))
    rows: list[dict] = []
    seen_ids: set[str] = set()
    nickname = ""
    hits: list[dict] = []

    def _take(items: list[dict]) -> bool:
        nonlocal nickname
        for n in items:
            card = n.get("note_card") or n
            nid = str(n.get("note_id") or card.get("note_id") or n.get("id") or "").strip()
            if not nid or nid in seen_ids:
                continue
            seen_ids.add(nid)
            u = card.get("user") or n.get("user") or {}
            if u.get("nickname") or u.get("nickName"):
                nickname = str(u.get("nickname") or u.get("nickName"))
            cover = card.get("cover") or n.get("cover") or {}
            cu = cover.get("url_default") or cover.get("url_pre") or (cover if isinstance(cover, str) else "")
            if isinstance(cu, list):
                cu = cu[0] if cu else ""
            ts = card.get("time") or n.get("time") or 0
            quality, resolution = _xhs_video_quality(card)
            rows.append({
                "id": nid,
                "title": str(card.get("display_title") or card.get("title") or card.get("desc") or "").strip()[:200] or f"小红书笔记 {nid}",
                "url": f"https://www.xiaohongshu.com/explore/{nid}",
                "cover": str(cu or ""),
                "duration": None,
                "published": time.strftime("%Y%m%d", time.localtime(ts / 1000)) if ts and ts > 1e11 else "",
                "author": str(u.get("nickname") or u.get("nickName") or nickname or ""),
                "quality": quality,
                "resolution": resolution,
            })
            if on_count:
                on_count(len(rows))
        return len(rows) >= limit

    def _on_response(data: dict, _req_url: str):
        hits.append({"data": data})
        d = (data.get("data") or {}) if isinstance(data.get("data"), dict) else {}
        u = d.get("user") or {}
        if u.get("nickname"):
            nonlocal nickname
            nickname = str(u["nickname"])
        return _take(d.get("notes") or [])

    g._cdp_capture_json(
        url, ("api/sns/web/v1/user_posted",),
        timeout=85, inject=(ck, ".xiaohongshu.com"), warmup=True,
        with_url=True, early_exit=False, scroll=True, max_rounds=35,
        on_response=_on_response,
    )

    # SSR 首屏兜底（登录态下 HTML 内可能直接带部分笔记）
    if not rows:
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": g.UA, "Cookie": ck,
                "Accept-Language": "zh-CN,zh;q=0.9",
            })
            with urllib.request.urlopen(req, timeout=12) as r:
                html = r.read().decode("utf-8", errors="replace")
            if _take(_xhs_state_notes(html)):
                return rows
        except Exception:
            pass

    if not rows:
        msg = _status_msg(hits, ("msg", "message", "status_msg"))
        raise LoginRequired("未能获取小红书主页笔记：登录态可能已过期或该主页需要分享链接中的 xsec_token。"
                            "请点「扫码登录小红书」重新登录，并从笔记分享页复制带 xsec_token 的主页链接后重试"
                            + (f"（{msg}）" if msg else ""))
    return rows


def _douyin_user_works(url: str, count: int = DEFAULT_LIMIT, on_count=None) -> list[dict]:
    """抖音主页作品采集（全量翻页版）。

    主路径：接口捕获 —— 浏览器原生签名 + 滚动触发 aweme/post 的 max_cursor 分页，
    每页约 18-20 条，翻页轮次与超时随目标条数动态放大（900+ 作品的账号也能持续翻页）。
    兜底路径：公开页 DOM 抽取（无需登录），结果与主路径按作品 id 合并去重。
    两条路径不再互斥：之前 DOM 只要采到首屏 20 余条就直接返回，导致 900+ 作品
    的账号永远只有 21 条；现在只要没达到目标条数就会继续翻页补齐。
    支持v.douyin.com 短链与视频/笔记页自动定位作者主页。"""
    limit = max(1, int(count or DEFAULT_LIMIT))
    url = _pick_scrape_url(url, "douyin")
    ck = _monitor_cookie_text("douyin")
    if ck and not _logged_in("douyin", ck):
        ck = ""
    rows: list[dict] = []
    seen_ids: set[str] = set()
    last_err = ""
    try:
        for r in _douyin_user_works_api(url, count, on_count):
            if r["id"] in seen_ids:
                continue
            seen_ids.add(r["id"])
            rows.append(r)
    except Exception as e:
        last_err = str(e)
    if len(rows) < limit:
        try:
            res = _cdp_profile_scrape(
                url, "douyin", limit - len(rows), timeout=80,
                on_count=(lambda n: on_count(len(rows) + n)) if on_count else None,
                inject=(ck, ".douyin.com") if ck else None)
            for r in _douyin_rows_from_dom(res.get("profile") or {}, res.get("collected") or [],
                                           limit - len(rows), url):
                if r["id"] in seen_ids:
                    continue
                seen_ids.add(r["id"])
                rows.append(r)
            last_err = last_err or res.get("blocked") or ""
        except Exception:
            pass
    if not rows:
        raise RuntimeError("未能读取抖音主页作品：分享短链可能已被平台限制匿名还原。"
                           "请在电脑浏览器打开作者主页，复制地址栏完整链接（https://www.douyin.com/user/…）重试"
                           + (f"（{last_err[:90]}）" if last_err else ""))
    return rows[:limit]


def _douyin_user_works_api(url: str, count: int = DEFAULT_LIMIT, on_count=None) -> list[dict]:
    """浏览器原生签名 + 滚动触发 max_cursor 分页，采集主页全量作品。

    翻页轮次与超时随目标条数动态放大：每页约 18-20 条、每轮滚动约 2.2 秒，
    900+ 作品的账号约需 50+ 轮 / 5-7 分钟，固定 45 轮会在中途截断。"""
    ck = _monitor_cookie_text("douyin")
    if ck and not _logged_in("douyin", ck):
        ck = ""  # 游客 Cookie 不注入，保留匿名尝试
    limit = max(1, int(count or DEFAULT_LIMIT))
    timeout = int(min(60 + limit * 0.4, 480))
    rounds = min(12 + (limit + 14) // 15, 140)
    rows: list[dict] = []
    seen_ids: set[str] = set()
    nickname = ""
    hits: list[dict] = []

    def _take(items: list[dict], user: dict | None = None) -> bool:
        nonlocal nickname
        if user and user.get("nickname"):
            nickname = str(user["nickname"])
        for a in items:
            aid = str(a.get("aweme_id") or "").strip()
            if not aid or aid in seen_ids:
                continue
            seen_ids.add(aid)
            video = a.get("video") or {}
            covers = (video.get("cover") or {}).get("url_list") or []
            author = a.get("author") or {}
            ts = a.get("create_time") or 0
            quality, resolution = _douyin_video_quality(video)
            stats = a.get("statistics") or {}
            rows.append({
                "id": aid,
                "title": str(a.get("desc") or "").strip()[:200] or f"抖音作品 {aid}",
                "url": f"https://www.douyin.com/video/{aid}",
                "cover": str(covers[0]) if covers else "",
                "duration": (int(video.get("duration") or 0) // 1000) or None,
                "published": time.strftime("%Y%m%d", time.localtime(ts)) if ts else "",
                "author": str(author.get("nickname") or nickname or ""),
                "quality": quality,
                "resolution": resolution,
                "likeCount": int(stats.get("digg_count") or 0),
                "commentCount": int(stats.get("comment_count") or 0),
                "collectCount": int(stats.get("collect_count") or 0),
                "shareCount": int(stats.get("share_count") or 0),
            })
            if on_count:
                on_count(len(rows))
        return len(rows) >= limit

    def _on_response(data: dict, _req_url: str):
        hits.append({"data": data})
        return _take(data.get("aweme_list") or [], data.get("user") or {})

    g._cdp_capture_json(
        url, ("aweme/v1/web/aweme/post",),
        timeout=timeout, inject=(ck, ".douyin.com") if ck else None,
        warmup=True, with_url=True, early_exit=False, scroll=True,
        max_rounds=rounds, on_response=_on_response,
    )

    if not rows:
        msg = _status_msg(hits)
        raise RuntimeError("抖音主页作品接口未返回数据" + (f"（{msg}）" if msg else "") +
                           "；请确认链接为有效主页后重试")
    return rows


def monitor_status() -> dict:
    with _LOCK:
        accounts = _accounts()
        # 小红书采集订阅已下线：把历史 xhs 订阅从清单中清除（作品记录保留，仅不再采集）
        if any(a.get("platform") == "xhs" for a in accounts):
            accounts = [a for a in accounts if a.get("platform") != "xhs"]
            _write(ACC_FILE, accounts)
        items = _items()
        cfg = _config()
    legacy = [a for a in accounts if a.get("platform") not in ALLOWED]
    return {
        "ok": True, "accounts": accounts, "items": items[:300],
        "itemCount": len(items), "newCount": sum(1 for x in items if x.get("isNew")),
        "auto": bool(cfg.get("auto", True)), "intervalMin": int(cfg.get("intervalMin") or 60),
        "legacyCount": len(legacy),
        "platforms": [{"id": "douyin", "label": "抖音"}],
        "login": {
            "douyin": {"loggedIn": _logged_in("douyin"), "keys": _cookie_keys(_monitor_cookie_text("douyin"))},
        },
    }


def monitor_set_auto(auto: bool = True, intervalMin: int = 60) -> dict:
    with _LOCK:
        cfg = _config()
        cfg["auto"] = bool(auto)
        cfg["intervalMin"] = max(5, min(1440, int(intervalMin or 60)))
        _write(CONF_FILE, cfg)
    return {"ok": True, **cfg}


def _quick_author_name(url: str, plat: str, timeout: int = 40) -> str:
    """快速解析主页作者昵称（只取 profile，不采作品列表）。"""
    try:
        target = _pick_scrape_url(url, plat)
        res = _cdp_profile_scrape(target, plat, 1, timeout=timeout)
        p = res.get("profile") or {}
        for k in ("nickname", "name", "h1", "title", "author"):
            v = str(p.get(k) or "").strip()
            if v:
                v = v.split("-")[0].strip()
                if v and v.lower() not in ("douyin", "抖音", "tiktok"):
                    return v[:60]
    except Exception:
        pass
    return ""


def _fill_author_name(aid: str, url: str, plat: str) -> None:
    """添加账号后后台解析作者昵称，自动填为备注（留空备注的账号专用）。"""
    nick = _quick_author_name(url, plat)
    if not nick:
        return
    with _LOCK:
        accs = _accounts()
        for cur in accs:
            if cur.get("id") == aid and (not str(cur.get("name") or "").strip() or cur.get("autoNamed")):
                cur["name"] = nick
                cur["autoNamed"] = False
                _write(ACC_FILE, accs)
                break


def monitor_add_account(name: str = "", platform: str = "", url: str = "",
                        intervalMin: int = 60) -> dict:
    url = str(url or "").strip()
    if not re.match(r"^https?://", url, re.I):
        raise ValueError("请填写完整的主页链接（以 http:// 或 https:// 开头）")
    plat = str(platform or "").strip() or _infer_platform(url)
    if plat not in ALLOWED or _infer_platform(url) not in ALLOWED:
        raise ValueError("对标账号目前仅支持抖音主页链接（小红书采集订阅已下线）")
    url = _normalize_account_url(url)
    with _LOCK:
        accs = _accounts()
        if any(a.get("url") == url or _normalize_account_url(a.get("url", "")) == url for a in accs):
            raise ValueError("该账号主页已订阅")
        rec = {
            "id": f"a{int(time.time() * 1000)}",
            "name": str(name or "").strip(),
            # 备注留空时标记 autoNamed：首次采集到作品后自动用作者昵称作为备注
            "autoNamed": not str(name or "").strip(),
            "platform": plat,
            "url": url,
            "intervalMin": max(5, min(1440, int(intervalMin or 60))),
            "enabled": True,
            "lastCheck": 0,
            "lastNew": 0,
            "lastError": "",
            "created": int(time.time() * 1000),
        }
        accs.insert(0, rec)
        _write(ACC_FILE, accs)
    if not str(rec.get("name") or "").strip():
        # 备注留空：后台立即解析主页作者昵称自动填入（采集时也会二次兜底回填）
        threading.Thread(target=_fill_author_name, args=(rec["id"], url, plat), daemon=True).start()
    return {"ok": True, "account": rec}


def monitor_delete_account(id: str) -> dict:
    with _LOCK:
        accs = _accounts()
        keep = [a for a in accs if a.get("id") != str(id)]
        _write(ACC_FILE, keep)
        seen = _seen()
        seen.pop(str(id), None)
        _write(SEEN_FILE, seen)
    return {"ok": True, "removed": len(accs) - len(keep)}


def monitor_toggle_account(id: str, enabled: bool = True) -> dict:
    with _LOCK:
        accs = _accounts()
        for a in accs:
            if a.get("id") == str(id):
                a["enabled"] = bool(enabled)
        _write(ACC_FILE, accs)
    return {"ok": True}


_QR_JS = r"""(() => {
  const pick = (els) => {
    for (const e of els) {
      const src = e.src || '';
      if (!src.startsWith('data:image/png;base64,') || src.length < 400) continue;
      const r = e.getBoundingClientRect();
      if (r.width >= 100 && r.height >= 100 && r.width <= 320 && r.height <= 320) return src;
    }
    return '';
  };
  return pick(document.querySelectorAll('img.qrcode-img, .qrcode-img img'))
      || pick(document.querySelectorAll('img'));
})()"""

_CLICK_LOGIN_JS = r"""(() => {
  const bs = [...document.querySelectorAll('button,[role=button]')]
    .filter(e => (e.innerText || '').trim() === '登录');
  const b = bs.find(e => String(e.className).includes('semi-button-primary')) || bs[0];
  if (!b) return null;
  const r = b.getBoundingClientRect();
  return {x: r.x + r.width / 2, y: r.y + r.height / 2};
})()"""


def _login_session_alive(plat: str) -> bool:
    """判断当前后台隐藏登录会话是否存活且对应目标平台。"""
    try:
        port = int(LOGIN_PORT_FILE.read_text(encoding="utf-8").strip())
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=2):
            return LOGIN_PLAT_FILE.read_text(encoding="utf-8").strip() == plat
    except Exception:
        return False


def _hide_login_windows():
    """把屏幕外登录进程残留的顶层窗口彻底隐藏，避免任务栏出现多余浏览器按钮。"""
    try:
        import ctypes
        from ctypes import wintypes
        pid = int(LOGIN_PID_FILE.read_text(encoding="utf-8").strip())
        u = ctypes.windll.user32
        cb_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _cb(hwnd, _):
            wpid = wintypes.DWORD()
            u.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
            if wpid.value == pid:
                u.ShowWindow(hwnd, 0)  # SW_HIDE
            return True
        u.EnumWindows(cb_type(_cb), 0)
    except Exception:
        pass


def monitor_login_start(plat: str) -> dict:
    """后台启动屏幕外隐藏 Edge（无可见浏览器窗口），供应用内二维码弹窗使用。"""
    if plat not in ALLOWED:
        raise ValueError("仅支持抖音 / 小红书扫码登录")
    edge = next((p for p in g.EDGE_CANDIDATES if p.is_file()), None)
    if not edge:
        raise RuntimeError("未找到 Microsoft Edge，无法启动登录会话")
    # 抖音直连 /login 会触发 passport callback 缺参报错（error_code 3），改打开首页后由 CDP 点「登录」
    url = "https://www.xiaohongshu.com/login" if plat == "xhs" else "https://www.douyin.com/"
    LOGIN_PROFILE.mkdir(parents=True, exist_ok=True)
    # 已有存活的隐藏会话时直接复用，避免重复拉起进程
    if _login_session_alive(plat):
        return {"ok": True, "reused": True, "hidden": True, "pid": 0, "url": url,
                "hint": "登录会话已就绪，请在应用内用 App 扫码"}
    monitor_login_close()
    (LOGIN_PROFILE / "DevToolsActivePort").unlink(missing_ok=True)
    LOGIN_PORT_FILE.unlink(missing_ok=True)
    cmd = [
        str(edge), f"--user-data-dir={LOGIN_PROFILE}",
        "--no-first-run", "--no-default-browser-check", "--disable-sync",
        "--remote-debugging-port=0",
        "--window-position=-32000,-32000", "--window-size=1024,760", url,
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
    LOGIN_PID_FILE.write_text(str(proc.pid), encoding="utf-8")
    dev = LOGIN_PROFILE / "DevToolsActivePort"
    t0 = time.time()
    while time.time() - t0 < 10 and not dev.is_file():
        time.sleep(0.2)
    if dev.is_file():
        try:
            LOGIN_PORT_FILE.write_text(dev.read_text(encoding="utf-8", errors="replace").splitlines()[0], encoding="utf-8")
            LOGIN_PLAT_FILE.write_text(plat, encoding="utf-8")
        except Exception:
            pass
    _hide_login_windows()
    return {"ok": True, "pid": proc.pid, "hidden": True, "url": url,
            "hint": "请在应用内用 App 扫码登录"}


def monitor_login_qr(plat: str) -> dict:
    """读取应用内扫码登录二维码（data URL）；若已扫码成功则自动保存登录态并关闭隐藏会话。

    必须是轻量、快速返回的接口：前端每 2.5 秒轮询一次，而常驻 worker 串行处理请求，
    因此这里绝不能做长时间阻塞等待（否则请求堆积，扫码成功信号会被堵在队列里几十秒）。
    首次进入最多等待 6 秒让登录页加载二维码，之后每次调用 <1 秒即返回。
    """
    if plat not in ALLOWED:
        raise ValueError("仅支持抖音 / 小红书")
    label = "小红书" if plat == "xhs" else "抖音"
    host = "https://www.xiaohongshu.com/" if plat == "xhs" else "https://www.douyin.com/"
    urls = [host, host.replace("www.", "edith.")] if plat == "xhs" else [host]

    # 若尚未有登录会话，先看已保存的 Cookie 是否已处于登录态
    first = not _login_session_alive(plat)
    if first:
        if _logged_in(plat):
            return {"ok": True, "loggedIn": True, "qr": "",
                    "hint": f"{label}已登录，现在可以采集"}
        monitor_login_start(plat)

    try:
        port = int(LOGIN_PORT_FILE.read_text(encoding="utf-8").strip())
    except Exception:
        return {"ok": False, "loggedIn": False, "qr": "",
                "error": "登录会话尚未就绪，请点「刷新二维码」重试"}
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=4) as r:
            pages = json.load(r)
    except Exception:
        return {"ok": False, "loggedIn": False, "qr": "",
                "error": "登录页面尚未就绪，请点「刷新二维码」重试"}
    target = next((p for p in pages if p.get("type") == "page"
                   and not (p.get("url") or "").startswith("chrome-extension")), None)
    if not target:
        return {"ok": False, "loggedIn": False, "qr": "",
                "error": "登录页面尚未就绪，请点「刷新二维码」重试"}

    def _check_cookies(ws) -> bool:
        ck_res = ws.call("Network.getCookies", {"urls": urls})
        ck = "; ".join(f"{c['name']}={c['value']}" for c in (ck_res.get("cookies") or [])
                       if ("xiaohongshu.com" in (c.get("domain") or "")
                           or "douyin.com" in (c.get("domain") or "")))
        if _logged_in(plat, ck):
            _save_monitor_cookie(plat, ck)
            try:
                monitor_login_close()
            except Exception:
                pass
            return True
        return False

    ws = g._CDP(target["webSocketDebuggerUrl"], timeout=8)
    qr = ""
    try:
        ws.call("Page.enable")
        ws.call("Runtime.enable")
        ws.call("Network.enable")
        _hide_login_windows()

        # 最高优先级：第一时间检查是否已扫码登录
        try:
            if _check_cookies(ws):
                return {"ok": True, "loggedIn": True, "qr": "",
                        "hint": f"{label}登录态已自动保存，现在可以采集"}
        except Exception:
            pass

        # 小红书残留的游客 web_session 会把 /login 自动重定向到 /explore，导致二维码不出现；
        # 这里清的是游客 Cookie。
        if plat == "xhs":
            try:
                href = (ws.call("Runtime.evaluate", {"expression": "location.href", "returnByValue": True})
                        .get("result") or {}).get("value") or ""
                if "/login" not in href:
                    for c in (ws.call("Network.getCookies", {"urls": urls}).get("cookies") or []):
                        ws.call("Network.deleteCookies", {"name": c["name"],
                                                          "domain": c.get("domain", ""),
                                                          "path": c.get("path", "/")})
                    ws.call("Page.navigate", {"url": urls[0]})
                    time.sleep(1.2)
            except Exception:
                pass

        # 首次登录页冷启动最多 20 秒，后续轮询 8 秒；避免首次误报「二维码暂未加载」
        deadline = time.time() + (20 if first else 8)
        clicked = False
        while time.time() < deadline:
            try:
                if _check_cookies(ws):
                    return {"ok": True, "loggedIn": True, "qr": "",
                            "hint": f"{label}登录态已自动保存，现在可以采集"}
            except Exception:
                pass
            try:
                val = (ws.call("Runtime.evaluate", {"expression": _QR_JS, "returnByValue": True}).get("result") or {})
                qr = val.get("value") or ""
                if qr:
                    break
                # 抖音首页需先点右上角「登录」才弹出二维码
                if plat == "douyin" and not clicked:
                    btn = (ws.call("Runtime.evaluate", {"expression": _CLICK_LOGIN_JS, "returnByValue": True})
                           .get("result") or {}).get("value")
                    if btn:
                        for typ in ("mouseMoved", "mousePressed", "mouseReleased"):
                            pr = {"x": btn["x"], "y": btn["y"]}
                            if typ != "mouseMoved":
                                pr.update({"button": "left", "clickCount": 1})
                            ws.call("Input.dispatchMouseEvent", {"type": typ, **pr})
                            time.sleep(0.06)
                        clicked = True
            except Exception:
                pass
            time.sleep(0.35)
        if not qr:
            return {"ok": False, "loggedIn": False, "qr": "",
                    "error": f"{label}二维码暂未加载，请点「刷新二维码」重试"}
        return {"ok": True, "loggedIn": False, "qr": qr,
                "hint": f"用{label} App 扫一扫并在手机上确认，成功后自动保存登录态"}
    finally:
        ws.close()


def monitor_login_close() -> dict:
    """优雅关闭登录窗口（CDP Browser.close），失败时回退 taskkill。"""
    try:
        port = int(LOGIN_PORT_FILE.read_text(encoding="utf-8").strip())
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=2) as r:
            ver = json.load(r)
        ws = g._CDP(ver["webSocketDebuggerUrl"], timeout=3)
        try:
            ws.call("Browser.close")
        finally:
            ws.close()
        time.sleep(0.8)
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=1)
        except Exception:
            LOGIN_PORT_FILE.unlink(missing_ok=True)
            LOGIN_PID_FILE.unlink(missing_ok=True)
            LOGIN_PLAT_FILE.unlink(missing_ok=True)
            (LOGIN_PROFILE / "DevToolsActivePort").unlink(missing_ok=True)
            return {"ok": True, "closed": 1}
    except Exception:
        pass
    try:
        pid = int(LOGIN_PID_FILE.read_text(encoding="utf-8").strip())
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=6,
                       creationflags=CREATE_NO_WINDOW)
    except Exception:
        pass
    LOGIN_PID_FILE.unlink(missing_ok=True)
    LOGIN_PORT_FILE.unlink(missing_ok=True)
    LOGIN_PLAT_FILE.unlink(missing_ok=True)
    (LOGIN_PROFILE / "DevToolsActivePort").unlink(missing_ok=True)
    return {"ok": True, "closed": 1}


def _login_cookies_via_cdp(plat: str) -> str:
    """直接从登录中的 Edge 会话读取目标站 Cookie，避免 SQLite 锁与解密时序问题。"""
    port = int(LOGIN_PORT_FILE.read_text(encoding="utf-8").strip())
    host = "https://www.xiaohongshu.com/" if plat == "xhs" else "https://www.douyin.com/"
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=4) as r:
        pages = json.load(r)
    target = next((p for p in pages if p.get("type") == "page"), None)
    if not target:
        return ""
    ws = g._CDP(target["webSocketDebuggerUrl"], timeout=8)
    try:
        ws.call("Network.enable")
        res = ws.call("Network.getCookies", {"urls": [host, host.replace("www.", "edith.") if plat == "xhs" else host]})
        pairs = res.get("cookies") or []
        return "; ".join(f"{c['name']}={c['value']}" for c in pairs
                         if ("xiaohongshu.com" in (c.get("domain") or "") or "douyin.com" in (c.get("domain") or "")))
    finally:
        ws.close()


def monitor_login_finish(plat: str) -> dict:
    """从登录窗口读取实时登录 Cookie 并保存；未登录时保持窗口打开以便继续扫码。"""
    if plat not in ALLOWED:
        raise ValueError("仅支持抖音 / 小红书")
    text = ""
    cdp_failed = False
    try:
        text = _login_cookies_via_cdp(plat)
    except Exception:
        cdp_failed = True
    # 注意：未确认登录时绝不关闭登录窗口，也不尝试解密浏览器 Cookie 库
    # （App-Bound 加密会产生 Failed to decrypt (RSA) 噪音且对小红书无效）。
    ok = bool(text) and _logged_in(plat, text)
    label = "小红书" if plat == "xhs" else "抖音"
    if not ok:
        return {"ok": False, "loggedIn": False, "keys": _cookie_keys(text),
                "error": (f"当前仍是小红书游客态（web_session 以 0300 开头），说明扫码未完成；"
                          f"请在应用内二维码弹窗用 App 扫码确认" if plat == "xhs" else
                          "尚未检测到抖音登录字段（sessionid / sid_tt），"
                          "请在应用内二维码弹窗扫码确认"),
                "cdpFailed": cdp_failed}
    _save_monitor_cookie(plat, text)
    monitor_login_close()
    return {"ok": True, "loggedIn": True, "keys": _cookie_keys(text),
            "hint": f"{label}登录态已保存，现在可以采集"}


def monitor_login_status(plat: str = "") -> dict:
    out = {}
    for p in (ALLOWED if not plat else (plat,)):
        if p not in ALLOWED:
            continue
        ck = _monitor_cookie_text(p)
        out[p] = {"loggedIn": _logged_in(p, ck), "keys": _cookie_keys(ck), "cookieLen": len(ck)}
    return {"ok": True, "login": out}


def _flat_playlist(url: str, count: int = DEFAULT_LIMIT, on_count=None) -> list[dict]:
    url = _normalize_account_url(url)
    plat = _infer_platform(url)
    if plat == "douyin":
        return _douyin_user_works(url, count, on_count)
    if plat == "xhs":
        return _xhs_user_works(url, count, on_count)
    raise RuntimeError("仅支持抖音 / 小红书账号主页；其它平台已停用")


def monitor_collect(id: str = "", maxPerAccount: int = DEFAULT_LIMIT) -> dict:
    """增量采集：滚动拉全主页作品，仅写入 seen.json 之外的新作品，并实时写进度。"""
    limit = max(1, min(int(maxPerAccount or DEFAULT_LIMIT), 1000))
    with _LOCK:
        accs = _accounts()
        seen = _seen()
        items = _items()
    targets = [a for a in accs
               if a.get("platform") in ALLOWED and _infer_platform(a.get("url", "")) in ALLOWED
               and (not id or a.get("id") == str(id)) and (id or a.get("enabled", True))]
    if not targets:
        _progress("done", running=False, detail="暂无启用的订阅账号")
        return {"ok": True, "checked": 0, "added": 0, "details": []}
    _progress("start", 0, len(targets), 0, 0, "", "准备采集")
    details = []
    added_total = 0
    found_total = 0
    for idx, a in enumerate(targets):
        aid = str(a.get("id"))
        name = str(a.get("name")) or "未备注"
        norm = _normalize_account_url(a.get("url", ""))
        if norm and norm != a.get("url"):
            a["url"] = norm
            with _LOCK:
                accs = _accounts()
                for cur in accs:
                    if cur.get("id") == aid:
                        cur["url"] = norm
                _write(ACC_FILE, accs)
        _progress("collecting", idx, len(targets), 0, added_total, name, "打开主页并加载登录态")
        try:
            rows = _flat_playlist(a["url"], limit, on_count=lambda n: _progress(
                "collecting", idx, len(targets), n, added_total, name, f"已发现 {n} 条作品"))
            # 备注默认按作者填入：未手动备注的账号，首次采到作品后自动用作者昵称作备注，
            # 并同步回填该账号历史条目的 accountName（近期作品按备注/作者分类即由此而来）
            if a.get("autoNamed") or re.match(r"^对标账号 \d+$", str(a.get("name") or "")):
                authors = [str(r.get("author") or "").strip() for r in rows]
                authors = [x for x in authors if x]
                if authors:
                    auto_name = Counter(authors).most_common(1)[0][0]
                    if auto_name and auto_name != a.get("name"):
                        with _LOCK:
                            accs = _accounts()
                            for cur in accs:
                                if cur.get("id") == aid:
                                    cur["name"] = auto_name
                                    cur["autoNamed"] = False
                            _write(ACC_FILE, accs)
                            items = _items()
                            for it in items:
                                if it.get("accountId") == aid:
                                    it["accountName"] = auto_name
                            _write(ITEM_FILE, items[:3000])
                        a["name"] = auto_name
                        name = auto_name
            known = set(map(str, seen.get(aid, [])))
            fresh = [r for r in rows if r["id"] not in known][:limit]
            with _LOCK:
                seen = _seen()
                items = _items()
                s = set(map(str, seen.get(aid, [])))
                exist = {x.get("key") for x in items}
                by_key = {x.get("key"): x for x in items}
                # 旧条目统计回填：早期 DOM 兜底条目只有点赞，接口路径重采到
                # 同一作品时把评论/收藏/转发/发布时间/清晰度补全
                for r in rows:
                    old = by_key.get(f"{aid}:{r['id']}")
                    if old and not (old.get("commentCount") or old.get("collectCount") or old.get("shareCount")) \
                            and (r.get("commentCount") or r.get("collectCount") or r.get("shareCount")):
                        old["likeCount"] = int(r.get("likeCount") or old.get("likeCount") or 0)
                        old["commentCount"] = int(r.get("commentCount") or 0)
                        old["collectCount"] = int(r.get("collectCount") or 0)
                        old["shareCount"] = int(r.get("shareCount") or 0)
                        if r.get("published") and not old.get("published"):
                            old["published"] = r["published"]
                        if r.get("quality") and not old.get("quality"):
                            old["quality"] = r["quality"]
                        if r.get("resolution") and not old.get("resolution"):
                            old["resolution"] = r["resolution"]
                added = 0
                for r in fresh:
                    key = f"{aid}:{r['id']}"
                    if r["id"] in s or key in exist:
                        continue
                    items.insert(0, {
                        "key": key, "id": r["id"], "accountId": aid,
                        "accountName": a.get("name") or "", "platform": a.get("platform") or _infer_platform(a["url"]),
                        "title": r["title"], "url": r["url"], "cover": r["cover"],
                        "duration": r.get("duration"), "published": r.get("published"), "author": r.get("author"),
                        "quality": r.get("quality") or "", "resolution": r.get("resolution") or "",
                        "likeCount": int(r.get("likeCount") or 0), "commentCount": int(r.get("commentCount") or 0),
                        "collectCount": int(r.get("collectCount") or 0), "shareCount": int(r.get("shareCount") or 0),
                        "kind": r.get("kind") or "",
                        "text": "", "category": "", "isNew": True,
                        "collectedAt": int(time.time() * 1000),
                    })
                    s.add(r["id"])
                    added += 1
                seen[aid] = list(s)[-2000:]
                _write(SEEN_FILE, seen)
                _write(ITEM_FILE, items[:3000])
                accs = _accounts()
                for cur in accs:
                    if cur.get("id") == aid:
                        cur["lastCheck"] = int(time.time() * 1000)
                        cur["lastNew"] = added
                        cur["lastError"] = ""
                _write(ACC_FILE, accs)
            added_total += added
            found_total += len(rows)
            warn = ""
            plat_now = a.get("platform") or _infer_platform(a["url"])
            if plat_now == "douyin" and 0 < len(rows) < max(1, int(limit * 0.6)):
                if not _logged_in("douyin"):
                    warn = ("抖音当前是游客态：平台只开放首屏约 20 条作品且拒绝翻页。"
                            "请先在「登录态与验证辅助」里扫码登录抖音（登录后显示「已登录」），"
                            "再点「采集」即可滚动翻页拉取全量作品")
                else:
                    warn = ("登录态下本次翻页到 %d 条后停止（平台风控）；稍后再点「采集」"
                            "会自动增量补齐其余作品" % len(rows))
            details.append({"id": aid, "name": a.get("name"), "found": len(rows), "added": added, "warning": warn})
            _progress("collecting", idx + 1, len(targets), len(rows), added_total, name,
                      warn or f"发现 {len(rows)} 条，新增 {added} 条")
        except Exception as e:
            msg = str(e)[:300]
            with _LOCK:
                accs = _accounts()
                for cur in accs:
                    if cur.get("id") == aid:
                        cur["lastCheck"] = int(time.time() * 1000)
                        cur["lastError"] = msg
                _write(ACC_FILE, accs)
            details.append({"id": aid, "name": a.get("name"), "error": msg})
            _progress("collecting", idx + 1, len(targets), 0, added_total, name, msg[:80])
    _progress("done", len(targets), len(targets), found_total, added_total, "",
              f"采集完成，发现 {found_total} 条，新增 {added_total} 条", running=False)
    return {"ok": True, "checked": len(targets), "added": added_total, "details": details}


def monitor_item_caption(key: str, text: str) -> dict:
    """采集条目提取文案后回写文本。"""
    with _LOCK:
        items = _items()
        hit = False
        for x in items:
            if x.get("key") == key:
                x["text"] = str(text or "")
                hit = True
                break
        if hit:
            _write(ITEM_FILE, items)
    return {"ok": hit}


def monitor_clear_items(ids: list[str] | None = None, resetSeen: bool = False) -> dict:
    with _LOCK:
        items = _items()
        want = {str(x) for x in (ids or [])}
        keep = [x for x in items if str(x.get("key")) not in want] if want else []
        removed = len(items) - len(keep)
        _write(ITEM_FILE, keep)
        if resetSeen and not want:
            # 全量清空时同步重置增量游标，避免下次采集因 seen 未清而显示「无新增」
            _write(SEEN_FILE, {})
    return {"ok": True, "removed": removed, "resetSeen": bool(resetSeen and not want)}


def monitor_due() -> list[str]:
    """返回当前已到采集周期的启用账号 ID（由 server.cjs 定时调用）。"""
    cfg = _config()
    if not cfg.get("auto", True):
        return []
    now = int(time.time() * 1000)
    out = []
    for a in _accounts():
        if a.get("platform") not in ALLOWED or not a.get("enabled", True):
            continue
        iv = int(a.get("intervalMin") or cfg.get("intervalMin") or 60) * 60000
        if now - int(a.get("lastCheck") or 0) >= iv:
            out.append(str(a.get("id")))
    return out


# ---------------------------------------------------------------------------
# 拆内容（钩子 / 观点 / 结构 / 受众 / 爆点）与找机会（可迁移观点与表达方向）
# ---------------------------------------------------------------------------
_HOOK_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("反常识否定式", ("不是", "别再", "千万别", "错了", "误区", "其实不", "根本不用", "都搞反", "未必")),
    ("疑问式", ("为什么", "怎么", "如何", "到底", "凭什么", "吗")),
    ("痛点式", ("难", "累", "烦", "坑", "亏", "焦虑", "失败", "没人", "不行", "踩雷")),
    ("利益承诺式", ("教你", "只需", "学会", "搞定", "秘诀", "方法", "技巧", "模板", "省")),
    ("身份场景式", ("如果你是", "新手", "老板", "宝妈", "学生", "打工人", "刚入行", "第一次")),
    ("故事式", ("我", "朋友", "客户", "那年", "有一次", "亲历", "亲身")),
]
_VIEW_HINTS = ("我认为", "其实", "本质", "核心", "关键", "不是", "而是", "说明", "意味着",
               "应该", "必须", "一定", "真相", "逻辑", "原因", "结论", "记住", "别把", "最重要")
_AUDIENCE_RE = re.compile(r"(?:适合|针对|面向|写给|如果你是|专门为)([^。！？!?\n，,；;：:]{2,14})")
_ANGLE_TEMPLATES: tuple[tuple[str, str], ...] = (
    ("新手避坑", "新手做{kw}最容易踩的 3 个坑，第 2 个几乎人人都中"),
    ("反常识", "关于{kw}，大多数人第一步就做反了"),
    ("实测验证", "{kw}实测 30 天：我只留下了真正有效的 2 个方法"),
    ("低成本方案", "不花冤枉钱做{kw}：低成本也能出效果的 3 个动作"),
    ("底层逻辑", "{kw}的底层逻辑：看懂这 1 点，比学 100 个技巧有用"),
    ("对比测评", "{kw}怎么选？把 3 种常见做法放在一起对比给你看"),
)
_HOOK_ADVICE = {
    "反常识否定式": "开场先打破常识，再给新结论，前 3 秒制造认知冲突",
    "数字清单式": "用「3 个要点 / 5 步」明确预期，正文逐条展开，方便观众收藏",
    "疑问式": "用观众正在困扰的问题开场，中段给出答案，结尾留一个反问",
    "痛点式": "先描述具体痛点场景，再给可执行动作，避免只贩卖焦虑",
    "利益承诺式": "开头直接给结果承诺，后面用步骤和案例兑现承诺",
    "身份场景式": "点名目标人群与场景，让对的人一眼觉得「这说的就是我」",
    "故事式": "用第一人称经历切入，先讲冲突再提炼可复用结论",
    "直给结论式": "开头先抛结论，再用 2-3 条理由支撑，节奏更快",
}


def _clean_sentence(value) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _sentences(text: str) -> list[str]:
    from backend import scripts as sc
    return sc._split_sentences(text)


def _hook_type(text: str) -> str:
    head = str(text or "")[:140]
    if re.search(r"[0-9一二三四五六七八九十]+\s*[个步招点条大]", head):
        return "数字清单式"
    for name, words in _HOOK_RULES:
        if any(w in head for w in words):
            return name
    return "直给结论式"


def _hook_of(title: str, text: str) -> dict:
    sents = _sentences(f"{title}\n{text}")
    hook_text = (sents[0] if sents else _clean_sentence(title or text))[:90]
    return {"text": hook_text, "type": _hook_type(f"{title} {hook_text}")}


def _viewpoints_of(text: str, limit: int = 5) -> list[str]:
    sents = _sentences(text)
    out: list[str] = []
    for s in sents:
        if any(h in s for h in _VIEW_HINTS) and 8 <= len(s) <= 120 and s not in out:
            out.append(s)
        if len(out) >= limit:
            break
    if not out:
        for s in sorted(sents, key=len, reverse=True):
            if 10 <= len(s) <= 120 and s not in out:
                out.append(s)
            if len(out) >= min(limit, 3):
                break
    return out


def _structure_of(text: str, title: str) -> dict:
    from backend import scripts as sc
    body = text if len(text.strip()) >= 12 else title
    try:
        an = sc.analyze_text(body, title)
    except Exception:
        an = {}
    stages = [{"role": o.get("role") or "正文", "text": o.get("text") or ""}
              for o in (an.get("outline") or [])]
    order: list[str] = []
    for s in stages:
        if s["role"] not in order:
            order.append(s["role"])
    return {
        "pattern": " → ".join(order[:6]) if order else "开场钩子 → 观点 → 收尾",
        "stages": stages[:8],
        "roleCounts": an.get("roleCounts") or {},
        "sentenceCount": int(an.get("sentenceCount") or 0),
    }


def _audience_of(text: str, title: str, keywords: list[str]) -> dict:
    from backend import scripts as sc
    src = f"{title} {text}"
    m = _AUDIENCE_RE.search(src)
    if m:
        seg = _clean_sentence(m.group(1)).strip("的了们")
        if seg and not re.search(r"[把被就都还也又很咱你您我他她它这那]", seg):
            return {"label": seg, "reason": "原文直接点名受众"}
    low = src.lower()
    best, hits = "", 0
    for ind, words in getattr(sc, "INDUSTRY_HINTS", {}).items():
        n = sum(1 for w in words if str(w).lower() in low)
        if n > hits:
            best, hits = ind, n
    if best:
        return {"label": f"{best}相关人群", "reason": "按内容关键词匹配行业"}
    if keywords:
        return {"label": f"关注「{keywords[0]}」的泛人群", "reason": "按核心关键词推断"}
    return {"label": "泛内容人群", "reason": "缺少正文，仅按标题推断"}


def _hotspots_of(text: str, title: str, keywords: list[str]) -> list[str]:
    out: list[str] = []
    for s in _sentences(text):
        if 8 <= len(s) <= 90 and re.search(r"[0-9]|[一二三四五六七八九十]+\s*[个步招点条]|[！!]|最|第一|千万|一定|必须", s):
            if s not in out:
                out.append(s)
        if len(out) >= 4:
            break
    for k in keywords[:3]:
        label = f"高频关键词：{k}"
        if k and label not in out:
            out.append(label)
    return out[:6]


_BAD_KW_START = tuple("先把被让给用做说看想要会能可不没很最更再还就都也又这那个们么吗呢吧啊")


def _title_keywords(title: str, text: str, top: int = 6) -> list[str]:
    """提炼主题词：标题加权、剔除动词/虚词开头的碎片。"""
    from backend import scripts as sc
    raw = [k for k, _ in sc._keywords(f"{title} {title} {text}", top=14)]
    out: list[str] = []
    for k in raw:
        if len(k) < 2 or k[0] in _BAD_KW_START:
            continue
        if any(k in x for x in out):
            continue
        out.append(k[:6])
        if len(out) >= top:
            break
    return out


def _deconstruct_one(item: dict) -> dict:
    title = _clean_sentence(item.get("title") or "")
    text = str(item.get("text") or "")
    # 标题词权重更高：重复标题，避免正文高频动词碎片盖过核心主题词
    kws = _title_keywords(title, text, top=6)
    return {
        "key": item.get("key", ""),
        "title": title,
        "url": item.get("url", ""),
        "platform": item.get("platform", ""),
        "accountName": item.get("accountName", ""),
        "analyzedChars": len(text.strip()),
        "textMissing": len(text.strip()) < 12,
        "hook": _hook_of(title, text),
        "viewpoints": _viewpoints_of(text or title),
        "structure": _structure_of(text, title),
        "audience": _audience_of(text, title, kws),
        "hotspots": _hotspots_of(text, title, kws),
        "keywords": kws,
    }


def _pick_analysis_items(keys, text, limit) -> list[dict]:
    keys = [str(k) for k in (keys or []) if str(k).strip()]
    src_text = str(text or "").strip()
    with _LOCK:
        items = _items()
    if keys:
        want = set(keys)
        sel = [x for x in items if str(x.get("key")) in want]
    elif src_text:
        sel = []
    else:
        sel = list(items)
    if src_text:
        sel = [{
            "key": "manual:input", "title": src_text[:40], "text": src_text,
            "url": "", "platform": "", "accountName": "手动输入",
        }] + sel
    cap = max(1, min(int(limit or 20), 50))
    sel = sel[:cap]
    if not sel:
        raise ValueError("没有可拆解的内容：请先采集作品，或粘贴一段文案")
    return sel


def monitor_deconstruct(keys: list[str] | None = None, text: str = "", limit: int = 20) -> dict:
    """拆内容：钩子 / 观点 / 内容结构 / 受众 / 爆点（离线规则，可对单条或批量）。"""
    sel = _pick_analysis_items(keys, text, limit)
    rows = [_deconstruct_one(x) for x in sel]
    hook_counts: dict[str, int] = {}
    kw_counts: dict[str, int] = {}
    patterns: dict[str, int] = {}
    for r in rows:
        ht = (r.get("hook") or {}).get("type") or "直给结论式"
        hook_counts[ht] = hook_counts.get(ht, 0) + 1
        for k in r.get("keywords") or []:
            kw_counts[k] = kw_counts.get(k, 0) + 1
        pat = (r.get("structure") or {}).get("pattern") or ""
        if pat:
            patterns[pat] = patterns.get(pat, 0) + 1
    summary = {
        "count": len(rows),
        "hookTypes": [{"type": k, "count": v} for k, v in sorted(hook_counts.items(), key=lambda kv: -kv[1])],
        "topKeywords": [k for k, _ in sorted(kw_counts.items(), key=lambda kv: -kv[1])[:8]],
        "commonStructure": max(patterns, key=patterns.get) if patterns else "",
        "textMissingCount": sum(1 for r in rows if r.get("textMissing")),
    }
    return {"ok": True, "count": len(rows), "items": rows, "summary": summary}


def monitor_opportunity(keys: list[str] | None = None, text: str = "", limit: int = 20) -> dict:
    """找机会：可迁移观点与表达方向（基于已采集内容或手动文案生成选题角度）。"""
    d = monitor_deconstruct(keys, text, limit)
    items = d.get("items") or []
    summary = d.get("summary") or {}
    top_kws = list(summary.get("topKeywords") or [])
    if not top_kws:
        for it in items:
            top_kws.extend(it.get("keywords") or [])
            if top_kws:
                break
    primary_kw = top_kws[0] if top_kws else "你的主题"
    topics = [{
        "title": f"{kw}｜3 个可落地选题与表达角度",
        "keyword": kw,
        "source": "聚合高频关键词",
        "platform": items[0].get("platform", "") if items else "",
    } for kw in top_kws[:4]]
    angles = []
    for idx, it in enumerate(items[:6]):
        kw = (it.get("keywords") or [primary_kw])[0]
        tpl_name, tpl = _ANGLE_TEMPLATES[idx % len(_ANGLE_TEMPLATES)]
        angles.append({
            "title": tpl.format(kw=kw),
            "template": tpl_name,
            "keyword": kw,
            "from": it.get("title", ""),
            "reason": f"沿用原内容「{(it.get('hook') or {}).get('type', '直给结论式')}」开场，替换成可迁移选题",
        })
    views = []
    for it in items[:8]:
        for vp in (it.get("viewpoints") or [])[:2]:
            views.append({
                "view": vp,
                "from": it.get("title", ""),
                "migration": f"保留观点结构，把案例、数据和人群替换为你所在行业的场景（主题：{primary_kw}）",
            })
        if len(views) >= 6:
            break
    expressions = []
    for row in (summary.get("hookTypes") or [])[:3]:
        ht = row.get("type") or "直给结论式"
        expressions.append({
            "direction": f"{ht}开场",
            "count": row.get("count", 0),
            "advice": _HOOK_ADVICE.get(ht, _HOOK_ADVICE["直给结论式"]),
        })
    common = summary.get("commonStructure") or ""
    if common:
        expressions.append({
            "direction": "结构复用",
            "count": len(items),
            "advice": f"套用「{common}」的骨架，替换成自己的案例与观点",
        })
    if not expressions:
        expressions.append({"direction": "直给结论式开场", "count": len(items),
                            "advice": _HOOK_ADVICE["直给结论式"]})
    return {
        "ok": True,
        "count": len(items),
        "keywords": top_kws[:8],
        "topics": topics,
        "angles": angles,
        "views": views,
        "expressions": expressions,
    }
