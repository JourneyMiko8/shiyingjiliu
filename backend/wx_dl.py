"""视频号下载修复通道。

根因：微信视频号每次接口请求都会同时返回新的加密文件 URL 与一次性 decode_key，
必须成对使用。wx_channel 每约 60 秒刷新 video_url 但不同步 decrypt_key，
且其「原始视频大小校验」会把 xWT111/xWT113 可播放流误判为低码率流拒存。

本模块绕开引擎内置下载器：
  1. 收集候选 (url, decode_key) 配对（浏览记录 + 引擎保存的接口快照）；
  2. 用官方 WASM 生成 131072 字节 Isaac64 密钥流，Range 探测前 32 字节，
     以 XOR 后的 MP4 ftyp 头判定配对是否有效；
  3. 仅对校验通过的配对完整下载，并解密前 131072 字节，保存为可播放 MP4。
"""
from __future__ import annotations

import base64
import json
import os
import re
import sqlite3
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

from backend import guanliu as g

ROOT = g.ROOT
ENGINE_DIR = ROOT / "engine" / "wx_channel"
DB = ENGINE_DIR / "downloads" / "records.db"
SNAP_DIR = ENGINE_DIR / "downloads" / "page_snapshots"
NODE = ROOT / "runtime" / "node.exe"
KS_JS = ROOT / "runtime" / "wx-decrypt" / "keystream.cjs"
PAIR_FILE = g.DATA / "wx-pairs.json"

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"
ENC_LEN = 131072
_LOCK = threading.Lock()
_KS_CACHE: dict[str, bytes] = {}
_TASKS: dict[str, dict] = {}
# 探测失败的 (url, key) 配对缓存：微信约 60 秒刷新一次配对，TTL 内不再重复请求失效组合
_BAD_PAIRS: dict[tuple[str, str], float] = {}
_BAD_TTL = 120


def _bad_since(url: str, key: str) -> bool:
    """该 (url, key) 是否在近期探测中判定失效。"""
    ck = (str(url or ""), str(key or ""))
    with _LOCK:
        t = _BAD_PAIRS.get(ck)
        if t is None:
            return False
        if time.time() - t > _BAD_TTL:
            _BAD_PAIRS.pop(ck, None)
            return False
        return True


def _log(line: str) -> None:
    try:
        g.DATA.mkdir(parents=True, exist_ok=True)
        with open(g.DATA / "wx-dl.log", "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {line}\n")
    except Exception:
        pass


def keystream(key: str) -> bytes:
    k = str(key).strip()
    if not k:
        raise ValueError("缺少解密密钥")
    with _LOCK:
        if k in _KS_CACHE:
            return _KS_CACHE[k]
    if not NODE.is_file() or not KS_JS.is_file():
        raise RuntimeError("本地视频号解密组件缺失（runtime/wx-decrypt）")
    out = subprocess.check_output(
        [str(NODE), str(KS_JS), "key", k],
        stdin=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        timeout=25,
        creationflags=0x08000000,  # CREATE_NO_WINDOW：避免每次解密都闪一个黑色控制台
    )
    ks = base64.b64decode(out)
    if len(ks) != ENC_LEN:
        raise RuntimeError("密钥流长度异常")
    with _LOCK:
        if len(_KS_CACHE) > 80:
            _KS_CACHE.clear()
        _KS_CACHE[k] = ks
    return ks


def _xor_head(data: bytes, ks: bytes) -> bytes:
    return bytes(a ^ b for a, b in zip(data, ks))


def _valid_head(dec: bytes) -> bool:
    return len(dec) >= 16 and dec[:4] == b"\x00\x00\x00\x20" and dec[4:8] == b"ftyp"


def probe_pair(url: str, key: str) -> bool:
    """Range 探测首 32 字节，通过 WASM 密钥流解密验证 MP4 ftyp 头。

    探测结果写入 _BAD_PAIRS，避免文案/下载管道对同一组失效配对反复整包下载。
    """
    if not url or not key:
        return False
    ck = (str(url), str(key))
    try:
        ks = keystream(key)
        req = urllib.request.Request(url, headers={"Range": "bytes=0-31", "User-Agent": UA})
        with urllib.request.urlopen(req, timeout=18) as r:
            head = r.read(32)
        ok = _valid_head(_xor_head(head, ks))
        with _LOCK:
            if ok:
                _BAD_PAIRS.pop(ck, None)
            else:
                _BAD_PAIRS[ck] = time.time()
        return ok
    except Exception as e:
        with _LOCK:
            _BAD_PAIRS[ck] = time.time()
        _log(f"probe failed key={key}: {e}")
        return False


def _load_pairs() -> list[dict]:
    try:
        if PAIR_FILE.is_file():
            data = json.loads(PAIR_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
    except Exception:
        pass
    return []


def _save_pairs(pairs: list[dict]) -> None:
    g.DATA.mkdir(parents=True, exist_ok=True)
    PAIR_FILE.write_text(json.dumps(pairs[-500:], ensure_ascii=False, indent=1), encoding="utf-8")


def _browse_rows() -> list[dict]:
    if not DB.is_file():
        return []
    try:
        con = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        rows = [dict(r) for r in con.execute(
            "select id,title,author,duration,size,cover_url,video_url,decrypt_key,browse_time,updated_at,created_at,page_url from browse_history order by browse_time desc"
        )]
        con.close()
        return rows
    except Exception as e:
        _log(f"browse db error: {e}")
        return []


_URL_RE = re.compile(r"https?://(?:finder\w*\.video\.qq\.com|findera\d\.video\.qq\.com)/[^\s\"'<>\\]+")
_KEY_RE = re.compile(r"(?:decode_key|decryptKey|decrypt_key|decodeKey)[\"'\s:=]+(\d{4,14})")


def _extract_pairs_from_text(text: str, vid: str = "", title: str = "", cover: str = "") -> list[dict]:
    """从引擎保存的接口快照 JSON / 日志中提取 (url, decode_key) 配对。"""
    out = []
    # 快照常见形态：同一对象内 "url": "https://finder..." 与 "decode_key": 123456
    for m in _URL_RE.finditer(text):
        url = m.group(0).rstrip(",\"'}];")
        url = url.replace("\\u0026", "&").replace("\\/", "/")
        seg_start = max(0, m.start() - 1200)
        seg = text[seg_start: min(len(text), m.end() + 1200)]
        # 优先限定在 url 所在的同一个 JSON 对象内取 key，避免跨对象「就近错配」
        lo = text.rfind("{", seg_start, m.start())
        hi = text.find("}", m.end(), min(len(text), m.end() + 1200))
        obj = text[lo + 1: hi] if (lo >= 0 and hi > lo) else ""
        km_list = list(_KEY_RE.finditer(obj)) if obj else []
        base = lo + 1 if km_list else seg_start
        if not km_list:
            km_list = list(_KEY_RE.finditer(seg))
        if not km_list:
            continue
        best = min(
            km_list,
            key=lambda km: min(abs((base + km.start(1)) - m.start()), abs((base + km.start(1)) - m.end())),
        ).group(1)
        out.append({"id": vid, "title": title, "cover": cover, "url": url, "key": str(best), "at": int(time.time() * 1000)})
    return out


def sync_pairs() -> dict:
    """扫描引擎接口快照与浏览记录，汇总所有候选 (url, key) 配对并标记失效组合。

    wx_channel 每约 60 秒刷新 video_url 但不同步 decrypt_key；
    一旦检测到「URL 已换、key 仍是旧值」，立即把旧 (url, key) 标记为 stale，
    避免文案/下载管道反复重试已过期的一次性密钥。
    """
    pairs = _load_pairs()
    # 历史配对去重（保留最新时间戳），避免同一 (url, key) 在候选循环中反复重试
    dedup: dict[tuple[str, str], dict] = {}
    for p in pairs:
        k = (str(p.get("url") or ""), str(p.get("key") or ""))
        if not k[0] or not k[1]:
            continue
        prev = dedup.get(k)
        if prev is None or (p.get("at") or 0) >= (prev.get("at") or 0):
            dedup[k] = p
    pairs = list(dedup.values())
    seen = set(dedup)
    added = 0

    def push(p: dict) -> None:
        nonlocal added
        k = (str(p.get("url") or ""), str(p.get("key") or ""))
        if k[0] and k[1] and k not in seen:
            seen.add(k)
            pairs.append(p)
            added += 1

    rows = _browse_rows()
    for r in rows:
        push({
            "id": r.get("id") or "", "title": r.get("title") or "",
            "cover": r.get("cover_url") or "", "url": r.get("video_url") or "",
            "key": str(r.get("decrypt_key") or ""), "at": int(time.time() * 1000),
        })

    if SNAP_DIR.is_dir():
        for fp in SNAP_DIR.rglob("*"):
            if not fp.is_file() or fp.stat().st_size > 4_000_000:
                continue
            try:
                txt = fp.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            for p in _extract_pairs_from_text(txt):
                push(p)

    # 标记失效配对：URL 刷新而 key 未同步，或近期 ftyp 探测已判失败
    cur_by_id = {
        str(r.get("id") or ""): (str(r.get("video_url") or ""), str(r.get("decrypt_key") or ""))
        for r in rows
    }
    for p in pairs:
        p_url, p_key = str(p.get("url") or ""), str(p.get("key") or "")
        cur = cur_by_id.get(str(p.get("id") or ""))
        reason = ""
        if cur and cur[0] and cur[1] and p_url != cur[0] and p_key == cur[1]:
            reason = "url_refreshed_key_stale"
        elif _bad_since(p_url, p_key):
            reason = "probe_failed"
        if reason:
            p["stale"] = reason
        else:
            p.pop("stale", None)

    # 保留最近 500 组，避免长期运行无限膨胀
    pairs = pairs[-500:]
    _save_pairs(pairs)
    return {"ok": True, "total": len(pairs), "added": added,
            "stale": sum(1 for p in pairs if p.get("stale")),
            "snapDir": str(SNAP_DIR), "snapExists": SNAP_DIR.is_dir()}


def candidates(video_id: str = "", include_stale: bool = False) -> list[dict]:
    pairs = _load_pairs()
    rows = {str(r.get("id")): r for r in _browse_rows()}
    # 当前浏览记录优先，其次同 video_id 的历史配对，再按时间倒序；去重并剔除失效配对
    scored = []
    seen = set()
    for p in pairs:
        u, k = str(p.get("url") or ""), str(p.get("key") or "")
        if not u or not k or (u, k) in seen:
            continue
        if not include_stale and (p.get("stale") or _bad_since(u, k)):
            continue
        seen.add((u, k))
        s = 0
        vid = str(p.get("id") or "")
        if video_id and vid == video_id:
            s += 100
        r = rows.get(vid)
        if r and u == str(r.get("video_url") or "") and k == str(r.get("decrypt_key") or ""):
            s += 50
        if p.get("title") and video_id and r and r.get("title") == p.get("title"):
            s += 20
        s += min(10, (p.get("at") or 0) // 10_000_000_000)
        scored.append((s, p))
    scored.sort(key=lambda x: x[0], reverse=True)
    res = [p for _, p in scored]
    if video_id and video_id in rows and not include_stale:
        r = rows[video_id]
        cur = {"id": video_id, "title": r.get("title") or "", "cover": r.get("cover_url") or "",
               "url": str(r.get("video_url") or ""), "key": str(r.get("decrypt_key") or ""),
               "at": int(time.time() * 1000)}
        ck = (cur["url"], cur["key"])
        if cur["url"] and cur["key"] and ck not in seen and not _bad_since(*ck):
            res.insert(0, cur)
    return res


def clear_browse_records() -> dict:
    """清除视频号浏览记录与一次性配对池；引擎后续新浏览的记录仍会正常写入。"""
    removed = 0
    locked = False
    if DB.is_file():
        try:
            con = sqlite3.connect(str(DB), timeout=5)
            cur = con.execute("select count(*) from browse_history")
            removed = int(cur.fetchone()[0])
            con.execute("delete from browse_history")
            con.commit()
            con.close()
        except Exception as e:
            locked = True
            _log(f"clear browse_history failed: {e}")
    old_pairs = len(_load_pairs())
    with _LOCK:
        _save_pairs([])
    return {"ok": not locked, "removed": removed, "pairsCleared": old_pairs,
            "note": "" if not locked else "浏览记录数据库正被引擎占用，配对池已清空；请停止监听后重试清除浏览记录"}


def delete_browse_records(ids: list[str] | None = None) -> dict:
    """按勾选的记录 ID 清除视频号浏览记录及对应配对；ids 为空时不删。"""
    want = [str(x) for x in (ids or []) if str(x)]
    if not want:
        return {"ok": True, "removed": 0, "pairsCleared": 0}
    removed = 0
    locked = False
    marks = ",".join("?" for _ in want)
    if DB.is_file():
        try:
            con = sqlite3.connect(str(DB), timeout=5)
            removed = con.execute(f"delete from browse_history where id in ({marks})", want).rowcount
            con.commit()
            con.close()
        except Exception as e:
            locked = True
            _log(f"delete browse_history failed: {e}")
    pairs = _load_pairs()
    keep = [p for p in pairs if str(p.get("id") or "") not in want]
    pairs_cleared = len(pairs) - len(keep)
    with _LOCK:
        _save_pairs(keep)
    return {"ok": not locked, "removed": removed, "pairsCleared": pairs_cleared,
            "note": "" if not locked else "浏览记录数据库正被引擎占用，配对池已更新；请停止监听后重试"}


def records() -> dict:
    rows = _browse_rows()
    pairs = _load_pairs()
    by_id: dict[str, list[dict]] = {}
    for p in pairs:
        if p.get("id"):
            by_id.setdefault(str(p["id"]), []).append(p)
    items = []
    for r in rows:
        vid = str(r.get("id") or "")
        cands = by_id.get(vid, [])
        items.append({
            "id": vid, "title": r.get("title") or "", "author": r.get("author") or "",
            "cover": r.get("cover_url") or "", "duration": r.get("duration") or 0,
            "size": r.get("size") or 0, "videoUrl": r.get("video_url") or "",
            "decryptKey": str(r.get("decrypt_key") or ""),
            "browseTime": r.get("browse_time") or "", "candidateCount": len({p.get("url") for p in cands}),
            "pageUrl": r.get("page_url") or "",
        })
    return {"ok": True, "records": items, "pairCount": len(pairs), "snapDir": str(SNAP_DIR)}


def _safe_name(title: str, vid: str) -> str:
    name = re.sub(r'[\\/:*?"<>|\r\n\t]', "_", (title or "").strip()).strip(" ._")
    if len(name) > 90:
        name = name[:90]
    return f"{name or '视频号'}_{str(vid)[-6:]}.mp4"


def _download_with_progress(url: str, key: str, target: Path, on_progress=None) -> int:
    """下载并解密视频到 target，支持断点续传与完整性校验。

    根因修复：视频号 CDN 会对大文件（如 110s 高清源 ≈180MB）中途掐断连接，
    旧实现把「提前 EOF」当正常下载结束 → 文件不完整 → 体积核对失败 →
    口播转写退化为仅配文。现改为：提前 EOF 自动用 Range 续传直至完整，
    并在结束时按 Content-Length 严格校验，杜绝半截文件流入后续流程。
    """
    ks = keystream(key)
    part = target.with_suffix(".mp4.part")
    total = 0
    done = 0
    last = 0.0
    MAX_TRIES = 6
    try:
        for attempt in range(MAX_TRIES):
            grew = False
            interrupted = False
            headers = {"User-Agent": UA}
            if done > 0:
                headers["Range"] = f"bytes={done}-"
            req = urllib.request.Request(url, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=60) as r, \
                        open(part, "r+b" if (done and part.is_file()) else "wb") as fh:
                    if done > 0 and getattr(r, "status", 200) != 206:
                        # 服务器不支持续传（回了整包 200）→ 丢弃旧半包从头下载
                        done = 0
                        fh.seek(0)
                        fh.truncate()
                    cr = r.headers.get("Content-Range") or ""
                    if "/" in cr:
                        try:
                            total = int(cr.rsplit("/", 1)[1])
                        except ValueError:
                            total = 0
                    if not total:
                        try:
                            total = int(r.headers.get("Content-Length") or 0) + done
                        except ValueError:
                            total = 0
                    fh.seek(done)
                    start = done
                    while True:
                        chunk = r.read(262144)
                        if not chunk:
                            break
                        pos = done
                        if pos < ENC_LEN:
                            n = min(len(chunk), ENC_LEN - pos)
                            chunk = _xor_head(chunk[:n], ks[pos:pos + n]) + chunk[n:]
                        fh.write(chunk)
                        done += len(chunk)
                        grew = grew or done > start
                        now = time.time()
                        if on_progress and (now - last > 0.25 or done == total):
                            last = now
                            pct = round(done * 100 / total, 1) if total else 0
                            on_progress({"percent": pct, "downloaded": done, "total": total})
            except Exception:
                if done > 0:
                    grew = True  # 已有进度 → 允许续传重试
                    interrupted = True
                else:
                    raise
            if interrupted or (total and done < total - 65536):
                if not grew or attempt == MAX_TRIES - 1:
                    raise RuntimeError(f"下载不完整（{done}/{total} 字节，CDN 中途断开）")
                time.sleep(1.0)  # CDN 限流断流 → 稍候续传
                continue
            break
        if done < 1024:
            raise RuntimeError("下载内容为空")
        with open(part, "rb") as fh:
            if not _valid_head(fh.read(16)):
                raise RuntimeError("解密后文件头校验失败")
        part.replace(target)
        return done
    except Exception:
        part.unlink(missing_ok=True)
        raise


def find_valid_pair(video_id: str = "", url: str = "", key: str = "") -> dict | None:
    """从候选池中找到第一组通过 ftyp 校验的 (url, key)。"""
    sync_pairs()
    cands = []
    if url and key:
        cands.append({"id": video_id, "url": url, "key": str(key)})
    cands.extend(candidates(video_id))
    tried = set()
    for c in cands[:24]:
        u, k = c.get("url", ""), str(c.get("key", ""))
        if not u or not k or (u, k) in tried:
            continue
        tried.add((u, k))
        if probe_pair(u, k):
            return c
    return None


def download_to_file(url: str, key: str, target: Path, on_progress=None) -> int:
    """供文案管道调用：下载并解密指定配对到 target。"""
    return _download_with_progress(url, str(key), target, on_progress)


def wx_save_dir(out_dir: str = "") -> Path:
    d = Path(out_dir) if out_dir and Path(out_dir).is_dir() else Path(g.settings().get("wxDir") or g.DATA / "downloads")
    d.mkdir(parents=True, exist_ok=True)
    return d


def start_wx_download(video_id: str, title: str = "", cover: str = "", out_dir: str = "") -> dict:
    """创建异步视频号下载任务，返回任务快照。"""
    tid = f"wx{int(time.time() * 1000)}_{threading.get_ident() % 1000}"
    save_dir = wx_save_dir(out_dir)
    task = {
        "id": tid, "videoId": str(video_id), "title": title or "视频号作品",
        "cover": cover, "percent": 0, "speed": "", "status": "running",
        "step": "校验链接与密钥…", "dir": str(save_dir),
        "created": int(time.time() * 1000), "error": "", "file": "", "label": "视频号",
    }
    with _LOCK:
        _TASKS[tid] = task
    threading.Thread(target=_run, args=(task, out_dir), daemon=True).start()
    return dict(task)


def _set(task: dict, **kw) -> None:
    with _LOCK:
        task.update(kw)


def _run(task: dict, out_dir: str) -> None:
    vid = task["videoId"]
    try:
        sync_pairs()
        cands = candidates(vid)
        if not cands:
            raise RuntimeError("未找到该视频的可用链接与密钥，请在微信中重新播放该视频后再试")

        row = next((r for r in _browse_rows() if str(r.get("id")) == str(vid)), None)
        if row:
            _set(task, title=row.get("title") or task["title"], cover=row.get("cover_url") or task["cover"])

        _set(task, step="校验链接与密钥…", percent=2)
        chosen = None
        tried = set()
        for c in cands[:24]:
            k = (c.get("url"), str(c.get("key")))
            if k in tried:
                continue
            tried.add(k)
            if probe_pair(c.get("url", ""), str(c.get("key", ""))):
                chosen = c
                break
        if not chosen:
            raise RuntimeError(
                "该视频的链接与解密密钥已过期（微信每次请求都会更换一次性密钥）。"
                "请在微信视频号里重新播放一次这条视频，待浏览记录刷新后点下载。"
            )

        save_dir = wx_save_dir(out_dir)
        target = save_dir / _safe_name(task["title"], vid)
        n = 1
        while target.exists():
            target = save_dir / _safe_name(f"{task['title']} ({n})", vid)
            n += 1
        _set(task, dir=str(save_dir), step="下载并解密中…")

        last = [0.0, 0]

        def on_progress(p: dict) -> None:
            now = time.time()
            dt = now - last[0]
            speed = ""
            if dt > 0.2:
                speed = f"{(p['downloaded'] - last[1]) / dt / 1024 / 1024:.1f} MB/s"
                last[0], last[1] = now, p["downloaded"]
            _set(task, percent=p["percent"], speed=speed, step="下载并解密中…")

        _download_with_progress(chosen["url"], str(chosen["key"]), target, on_progress)
        size = target.stat().st_size
        _log(f"OK id={vid} title={task['title'][:40]} size={size} key={chosen['key']}")
        _set(task, status="completed", percent=100, speed="", step="已完成", file=str(target), error="")
        # 同步写入下载历史，便于在「下载记录」按平台汇总与定位
        g.add_history({
            "id": task["id"], "title": task["title"], "url": chosen["url"],
            "label": "视频号", "file": str(target), "dir": str(save_dir),
            "platform": "视频号", "cover": task.get("cover", ""), "size": size,
            "at": int(time.time() * 1000),
        })
    except Exception as e:
        _log(f"FAIL id={vid} err={e}")
        _set(task, status="failed", error=str(e)[-400:], speed="", step="下载失败")


def wx_tasks() -> list[dict]:
    with _LOCK:
        return [dict(v) for v in sorted(_TASKS.values(), key=lambda x: x["created"], reverse=True)[:30]]


def clear_tasks() -> dict:
    """清空视频号下载任务列表（不删除浏览记录与配对池）。"""
    with _LOCK:
        n = len(_TASKS)
        _TASKS.clear()
    return {"ok": True, "removed": n}


def delete_wx_tasks(ids: list[str], delete_files: bool = False) -> dict:
    """按勾选 ID 删除视频号下载任务，可选同时删除落盘文件。"""
    want = {str(x) for x in (ids or [])}
    with _LOCK:
        files = [t.get("file") for t in _TASKS.values()
                 if str(t.get("id")) in want and t.get("file")] if delete_files else []
        removed = 0
        for k in list(_TASKS):
            if str(k) in want:
                _TASKS.pop(k, None)
                removed += 1
    deleted = 0
    if delete_files:
        from backend import studio
        r = studio.delete_files(files)
        deleted = int(r.get("deleted") or 0)
    return {"ok": True, "removed": removed, "deleted": deleted}
