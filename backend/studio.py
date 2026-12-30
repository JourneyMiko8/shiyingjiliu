"""拾影·集流 —— 素材库、清理与目录打开内核。

全部本地执行，零外部服务。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

try:
    import winreg
except Exception:
    winreg = None

from backend import guanliu as g

ROOT = g.ROOT
DATA = g.DATA
HISTORY_FILE = g.HISTORY_FILE
LIBRARY_FILE = DATA / "library.json"
NOTES_FILE = DATA / "script-notes.json"


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return default


def _write_json(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def _allowed_roots() -> list[str]:
    cfg = g.settings()
    roots = [
        str(DATA),
        str(DATA / "downloads"),
        str(DATA / "captions"),
        str(ROOT / "engine" / "wx_channel" / "downloads"),
    ]
    for k in ("dir", "wxDir"):
        if cfg.get(k):
            roots.append(str(cfg[k]))
    out = []
    for r in roots:
        try:
            out.append(os.path.normcase(os.path.abspath(r)))
        except Exception:
            pass
    return list(dict.fromkeys(out))


def safe_unlink(fp: str) -> bool:
    """仅允许删除下载/文案目录内的文件，避免误删个人目录。"""
    try:
        p = os.path.abspath(fp)
        if not os.path.isfile(p):
            return False
        roots = _allowed_roots()
        if not any(os.path.commonpath([p, r]) == r for r in roots):
            return False
        os.unlink(p)
        return True
    except Exception:
        return False


def delete_files(paths: list[str]) -> dict:
    deleted = 0
    skipped = 0
    for p in paths or []:
        if safe_unlink(str(p)):
            deleted += 1
        else:
            skipped += 1
    return {"ok": True, "deleted": deleted, "skipped": skipped}


def clear_history(scope: str = "all", delete_files_flag: bool = False) -> dict:
    """按范围清空下载记录与素材索引；可选同时删除对应的本地文件。"""
    rows = _read_json(HISTORY_FILE, [])
    if scope == "link":
        keep = [r for r in rows if r.get("platform") == "视频号"]
    elif scope == "wx":
        keep = [r for r in rows if r.get("platform") != "视频号"]
    else:
        keep = []
    removed = [r for r in rows if r not in keep]
    deleted = 0
    files_to_delete = [str(r.get("file") or "") for r in removed]

    # 素材库的历史遗留索引文件也要一并清空，否则会出现「清空 0 条」的假成功
    if scope in ("all", "library") and LIBRARY_FILE.is_file():
        try:
            lib_rows = _read_json(LIBRARY_FILE, []) or []
            files_to_delete += [str(r.get("file") or "") for r in lib_rows if isinstance(r, dict)]
            removed_count_extra = len(lib_rows)
            _write_json(LIBRARY_FILE, [])
        except Exception:
            removed_count_extra = 0
    else:
        removed_count_extra = 0

    if delete_files_flag:
        for fp in dict.fromkeys(files_to_delete):
            if safe_unlink(fp):
                deleted += 1
    _write_json(HISTORY_FILE, keep)
    return {"ok": True, "removed": max(len(removed), removed_count_extra), "deleted": deleted}


def library_delete(files: list[str], delete_files_flag: bool = False) -> dict:
    """按勾选的文件路径从下载历史与素材索引中精确移除，可选同时删除本地文件。"""
    targets = {os.path.normcase(os.path.abspath(str(x))) for x in (files or []) if x}
    if not targets:
        return {"ok": True, "removed": 0, "deleted": 0}
    rows = _read_json(HISTORY_FILE, [])
    keep = [r for r in rows if os.path.normcase(os.path.abspath(str(r.get("file") or ""))) not in targets]
    removed = len(rows) - len(keep)
    lib_rows = _read_json(LIBRARY_FILE, []) or []
    lib_keep = [r for r in lib_rows if os.path.normcase(os.path.abspath(str(r.get("file") or ""))) not in targets]
    lib_removed = len(lib_rows) - len(lib_keep)
    _write_json(HISTORY_FILE, keep)
    if LIBRARY_FILE.is_file():
        _write_json(LIBRARY_FILE, lib_keep)
    deleted = 0
    if delete_files_flag:
        for fp in targets:
            if safe_unlink(fp):
                deleted += 1
    return {"ok": True, "removed": max(removed, lib_removed), "deleted": deleted}


def open_url(url: str) -> dict:
    """通过系统默认浏览器打开 http(s) 原链接（ShellExecute，前台可见）。"""
    target = str(url or "").strip()
    if not re.match(r"^https?://", target, re.I):
        return {"ok": False, "error": "不是有效的网页链接"}
    try:
        os.startfile(target)
        return {"ok": True, "url": target}
    except Exception as e:
        return {"ok": False, "error": f"打开原链接失败：{e}"}


def open_path(path: str, folder: bool = True) -> dict:
    """通过 Windows ShellExecute 打开目录或定位文件，保证前台可见。"""
    target = str(path or "").strip()
    if re.match(r"^https?://", target, re.I):
        return open_url(target)
    target = os.path.abspath(target)
    if not target or target == os.path.abspath("."):
        raise ValueError("目录为空，请先设置保存目录")
    # 若请求打开「所在文件夹」，且目标不是已存在目录，一律取其父目录；
    # 绝不把「xxx_审片报告.md」这类已失效文件路径当作目录新建。
    if folder and not os.path.isdir(target):
        shell_target = os.path.dirname(target) or str(DATA)
    else:
        shell_target = target
    if not os.path.exists(shell_target):
        return {"ok": False, "error": f"目标目录不存在：{shell_target}"}
    try:
        os.startfile(shell_target)
    except Exception:
        try:
            subprocess.Popen(["explorer.exe", shell_target], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
        except Exception as e:
            return {"ok": False, "error": f"打开失败：{e}"}
    return {"ok": True, "path": shell_target}


def thumb_for(file: str) -> dict:
    """从本地视频抽取一张缩略图（缓存到 data/thumbs/），供下载队列展示。"""
    src = os.path.abspath(str(file or "").strip())
    if not src or not os.path.isfile(src):
        return {"ok": False, "error": "文件不存在"}
    thumbs = DATA / "thumbs"
    thumbs.mkdir(parents=True, exist_ok=True)
    key = hashlib.md5((src + "|" + str(os.path.getmtime(src))).encode("utf-8")).hexdigest()[:16]
    out = thumbs / f"{key}.jpg"
    if out.is_file() and out.stat().st_size > 512:
        return {"ok": True, "file": str(out)}
    ff = g.RUNTIME / "ffmpeg.exe"
    if not ff.is_file():
        return {"ok": False, "error": "ffmpeg 缺失"}
    from backend import procs
    code, _, _ = procs.run([str(ff), "-y", "-hide_banner", "-loglevel", "error",
                            "-ss", "1", "-i", src, "-frames:v", "1",
                            "-vf", "scale=240:-2", "-q:v", "4", str(out)], timeout=45)
    if code != 0 or not out.is_file() or out.stat().st_size < 512:
        return {"ok": False, "error": "抽帧失败"}
    return {"ok": True, "file": str(out)}


# ==================== 素材库：平台_作者_日期_标题_作品ID ====================
WORK_ID_PATTERNS = [
    re.compile(r"/video/(\d+)", re.I),                       # 抖音
    re.compile(r"/explore/([0-9a-fA-F]{12,})", re.I),         # 小红书
    re.compile(r"/discovery/item/([0-9a-fA-F]+)", re.I),
    re.compile(r"(BV[0-9A-Za-z]{10})", re.I),                 # B站
    re.compile(r"(av\d{5,})", re.I),
    re.compile(r"photoId=(\d+)", re.I),                       # 快手
    re.compile(r"/short/([\w-]{6,})", re.I),
    re.compile(r"[\?&](?:id|vid|videoid)=(\d{6,})", re.I),    # 视频号/通用
]


def work_id_of(url: str, fallback: str = "") -> str:
    s = str(url or "")
    for pat in WORK_ID_PATTERNS:
        m = pat.search(s)
        if m:
            return m.group(1)
    digits = re.findall(r"\d{10,}", s)
    if digits:
        return digits[-1]
    return str(fallback or "")


def safe_part(s: str, max_len: int = 48) -> str:
    t = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", str(s or "").strip())
    t = re.sub(r"\s+", " ", t).strip(" ._")
    return (t[:max_len] or "未命名")


def standard_name(platform: str, author: str, date: str, title: str, work_id: str, ext: str) -> str:
    parts = [safe_part(platform, 12), safe_part(author, 20), safe_part(date, 8),
             safe_part(title, 48), safe_part(work_id, 24)]
    return "_".join(p for p in parts if p) + (ext or "")


def _caption_meta() -> dict[str, dict]:
    out = {}
    base = DATA / "captions"
    if not base.is_dir():
        return out
    for d in base.iterdir():
        if not d.is_dir():
            continue
        m = _read_json(d / "meta.json", None)
        if not isinstance(m, dict):
            continue
        key = str(m.get("url") or "")
        if key:
            out[key] = m
        txt = d / "transcript.txt"
        if txt.is_file():
            try:
                out.setdefault(key, {})["transcript"] = txt.read_text(encoding="utf-8-sig")[:20000]
            except Exception:
                pass
    return out


def _wx_records_map() -> dict[str, dict]:
    out = {}
    db = ROOT / "engine" / "wx_channel" / "downloads" / "records.db"
    if not db.is_file():
        return out
    try:
        con = sqlite3.connect(str(db))
        for row in con.execute("select id, title, author, duration, size, cover_url, video_url, create_time from browse_history"):
            out[str(row[0])] = {
                "id": str(row[0]), "title": row[1] or "", "author": row[2] or "",
                "duration": row[3] or 0, "size": row[4] or 0, "cover": row[5] or "",
                "url": row[6] or "", "at": row[7] or 0,
            }
        con.close()
    except Exception:
        pass
    return out


def library_index() -> dict:
    """汇总所有下载与文案产出，按 平台_作者_日期_标题_作品ID 给出规范名。"""
    cap_meta = _caption_meta()
    wx_map = _wx_records_map()
    rows = [r for r in (_read_json(HISTORY_FILE, []) or []) if isinstance(r, dict)]
    # 本地文件已被删除的下载记录不再计入素材库，且同步清理历史索引，
    # 避免左侧「素材库」角标仍显示旧数字而右侧列表为空。
    valid_rows = [r for r in rows if os.path.isfile(str(r.get("file") or ""))]
    pruned = len(rows) - len(valid_rows)
    if pruned:
        _write_json(HISTORY_FILE, valid_rows)
    rows = valid_rows
    items = []
    seen = set()
    platforms = set()
    authors = set()
    dates = set()

    def add(fp, title, platform, url, at, cover="", author="", work_id="", size=0, transcript="", kind=""):
        fp = str(fp or "")
        if not fp or fp in seen:
            return
        seen.add(fp)
        p = os.path.abspath(fp)
        ext = os.path.splitext(p)[1]
        exists = os.path.isfile(p)
        if not exists:
            return
        if not kind:
            low = ext.lower()
            kind = "图文" if low in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".heic", ".avif", ".txt", ".md", ".json", ".srt") else "视频"
        st = os.stat(p)
        size = size or st.st_size
        ts = at or round(st.st_mtime * 1000)
        if ts > 1e12:
            ts /= 1000
        date = datetime.fromtimestamp(ts).strftime("%Y%m%d")
        m = cap_meta.get(str(url or "")) or {}
        author = author or m.get("author") or ""
        platform = platform or m.get("platform") or "未分类"
        platform = {"douyin": "抖音", "xhs": "小红书", "bilibili": "哔哩哔哩",
                    "kuaishou": "快手", "youtube": "YouTube", "wx": "视频号", "weixin": "视频号"}.get(platform, platform)
        if platform == "视频号":
            for w in wx_map.values():
                if safe_part(w.get("title"), 18) and safe_part(title, 18) and (
                    safe_part(w["title"], 18) in safe_part(title, 48)
                    or safe_part(title, 18) in safe_part(w["title"], 48)
                ):
                    author = author or w.get("author") or ""
                    work_id = work_id or w.get("id") or ""
                    cover = cover or w.get("cover") or ""
                    break
        author = author or "未知作者"
        work_id = work_id or work_id_of(url)
        std = standard_name(platform, author, date, title, work_id, ext)
        cur = os.path.basename(p)
        platforms.add(platform)
        authors.add(author)
        dates.add(date)
        items.append({
            "id": p, "file": p, "dir": os.path.dirname(p),
            "title": title, "platform": platform, "author": author,
            "date": date, "workId": work_id, "url": url or "",
            "cover": cover, "size": size, "at": round(ts * 1000),
            "ext": ext.lower().lstrip("."), "kind": kind, "currentName": cur,
            "standardName": std, "needRename": cur != std,
            "transcript": transcript or m.get("transcript", ""),
        })

    for r in rows:
        add(r.get("file"), r.get("title") or os.path.basename(str(r.get("file") or "")),
            r.get("platform") or "", r.get("url") or "", r.get("at") or 0,
            r.get("cover") or "", "", "", r.get("size") or 0,
            kind="图文" if str(r.get("label") or "").startswith("图文") else "")
    # 文案记录（即使未进下载历史也纳入素材库）
    for url, m in cap_meta.items():
        if not m.get("title"):
            continue
        cap_dir = DATA / "captions"
        if not cap_dir.is_dir():
            break
        for d in cap_dir.iterdir():
            if d.is_dir() and _read_json(d / "meta.json", {}) == m:
                txt = d / "transcript.txt"
                if txt.is_file():
                    add(str(txt), m["title"], m.get("platform") or "", url,
                        round(txt.stat().st_mtime * 1000), "", m.get("author") or "",
                        work_id_of(url), txt.stat().st_size, m.get("transcript", ""))
                break
    items.sort(key=lambda x: x["at"], reverse=True)
    return {
        "ok": True, "items": items, "pruned": pruned,
        "platforms": sorted(platforms), "authors": sorted(authors), "dates": sorted(dates, reverse=True),
        "pattern": "平台_作者_日期_标题_作品ID",
    }


# ==================== 脚本表拆解备注 ====================
def script_notes() -> dict:
    return _read_json(NOTES_FILE, {})


def save_script_note(id: str, note: str) -> dict:
    notes = script_notes()
    key = str(id or "").strip()
    if not key:
        return {"ok": False, "error": "缺少条目 ID"}
    notes[key] = str(note or "")
    _write_json(NOTES_FILE, notes)
    return {"ok": True, "id": key}


def kill_orphan_wx() -> dict:
    """清理残留 wx_channel 进程与 2025/2026/2027 端口占用（在 Python 侧执行，避免 Node 同步 spawn）。

    所有控制台子进程都必须带 CREATE_NO_WINDOW：taskkill / powershell 属控制台程序，
    不加标志时每次调用都会在桌面闪现一个黑色 cmd 窗口。
    """
    import socket
    import subprocess as sp

    no_window = 0x08000000  # CREATE_NO_WINDOW

    def ports_busy():
        out = []
        for port in (2025, 2026, 2027):
            s = socket.socket()
            s.settimeout(0.4)
            try:
                s.connect(("127.0.0.1", port))
                out.append(port)
            except Exception:
                pass
            finally:
                s.close()
        return out

    for _ in range(2):
        try:
            sp.run(["taskkill", "/T", "/F", "/IM", "wx_channel.exe"],
                   stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL,
                   timeout=5, creationflags=no_window)
        except Exception:
            pass
        time.sleep(0.25)
        if not ports_busy():
            return {"ok": True, "portsClear": True}

    # 兜底：按端口定位占用进程并结束（仅限引擎三个端口）
    try:
        ps = r"(Get-NetTCPConnection -State Listen -LocalPort 2025,2026,2027 -ErrorAction SilentlyContinue).OwningProcess | Sort-Object -Unique"
        out = sp.check_output(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                              stdin=sp.DEVNULL, stderr=sp.DEVNULL, timeout=8, text=True,
                              errors="replace", creationflags=no_window)
        for pid in str(out).split():
            if pid.isdigit():
                try:
                    sp.run(["taskkill", "/F", "/PID", pid], stdin=sp.DEVNULL,
                           stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=5,
                           creationflags=no_window)
                except Exception:
                    pass
    except Exception:
        pass
    time.sleep(0.35)
    return {"ok": True, "portsClear": not ports_busy()}


def proxy_action(action: str = "get", backup: str = "") -> dict:
    """由常驻 Python 内核读写 HKCU 系统代理，避免在 Node 进程内频繁 spawnSync。"""
    if winreg is None:
        return {}
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"

    def read_all():
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ)
        out = {}
        try:
            for name in ("ProxyEnable", "ProxyServer", "AutoConfigURL"):
                try:
                    out[name] = winreg.QueryValueEx(k, name)[0]
                except Exception:
                    out[name] = None
        finally:
            winreg.CloseKey(k)
        return out

    def notify_wininet():
        """通知 WinINET 立即重新读取代理设置，否则部分应用仍按旧值或缓存解析。"""
        try:
            import ctypes
            wininet = ctypes.windll.wininet
            wininet.InternetSetOptionW(0, 39, 0, 0)  # INTERNET_OPTION_SETTINGS_CHANGED
            wininet.InternetSetOptionW(0, 37, 0, 0)  # INTERNET_OPTION_REFRESH
        except Exception:
            pass

    def write_val(name, value, typ):
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_ALL_ACCESS)
        try:
            if value is None:
                try:
                    winreg.DeleteValue(k, name)
                except Exception:
                    pass
            else:
                winreg.SetValueEx(k, name, 0, typ, value)
        finally:
            winreg.CloseKey(k)

    def ours(cur: dict) -> bool:
        return (int(cur.get("ProxyEnable") or 0) == 1
                and "127.0.0.1:2025" in str(cur.get("ProxyServer") or ""))

    if action == "set":
        cur = read_all()
        if backup and not os.path.isfile(backup) and not ours(cur):
            # 只在首次接管时备份用户原始设置，避免把本程序自己的代理当成原始状态
            try:
                with open(backup, "w", encoding="utf-8") as fh:
                    json.dump(cur, fh, ensure_ascii=False)
            except Exception:
                pass
        write_val("ProxyEnable", 1, winreg.REG_DWORD)
        write_val("ProxyServer", "127.0.0.1:2025", winreg.REG_SZ)
        notify_wininet()
    elif action == "restore":
        restored = False
        if backup and os.path.isfile(backup):
            try:
                with open(backup, "r", encoding="utf-8-sig") as fh:
                    prev = json.load(fh)
                write_val("ProxyEnable", int(prev.get("ProxyEnable") or 0), winreg.REG_DWORD)
                write_val("ProxyServer", prev.get("ProxyServer"), winreg.REG_SZ)
                write_val("AutoConfigURL", prev.get("AutoConfigURL"), winreg.REG_SZ)
                restored = True
            except Exception:
                restored = False
            try:
                os.unlink(backup)
            except Exception:
                pass
        cur = read_all()
        # 备份缺失或备份本身仍指向本程序时，兜底关闭，绝不让系统代理停在死端口
        if (not restored and ours(cur)) or ours(cur):
            write_val("ProxyEnable", 0, winreg.REG_DWORD)
            write_val("ProxyServer", None, winreg.REG_SZ)
        notify_wininet()
    elif action == "off":
        write_val("ProxyEnable", 0, winreg.REG_DWORD)
        write_val("ProxyServer", None, winreg.REG_SZ)
        notify_wininet()
        try:
            if backup and os.path.isfile(backup):
                os.unlink(backup)
        except Exception:
            pass
    return read_all()


