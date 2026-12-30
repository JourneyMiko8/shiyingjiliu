"""拾影·集流 —— 链接提取文案（参考 lyxdream/obsidian-content-capture-backend）。

本地流水线：解析分享文案 → 提取配文 / 无水印视频 → FFmpeg 抽音频 → 本地 faster-whisper 转写 → zhconv 转简体。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

import numpy as np

from backend import guanliu as g

CAPTION_DIR = g.DATA / "captions"
WHISPER_DIR = g.RUNTIME / "whisper"
_LOCK = threading.Lock()
_JOBS: dict[str, dict] = {}
MAX_JOB_SECONDS = 600  # 单任务最长耗时，超时自动失败，避免「提交中」永挂（大文件下载+转写可能较久）


def _load_persisted() -> None:
    """从磁盘恢复历史文案记录，重启后文案记录不丢失。"""
    if not CAPTION_DIR.is_dir():
        return
    for meta_file in CAPTION_DIR.glob("*/meta.json"):
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
        except Exception:
            continue
        jid = str(meta.get("id") or meta_file.parent.name)
        if not jid or jid in _JOBS:
            continue
        txt_file = meta_file.parent / "transcript.txt"
        text = ""
        try:
            if txt_file.is_file():
                text = txt_file.read_text(encoding="utf-8")
        except Exception:
            pass
        _JOBS[jid] = {
            "id": jid,
            "url": str(meta.get("url") or ""),
            "title": str(meta.get("title") or ""),
            "author": str(meta.get("author") or ""),
            "platform": str(meta.get("platform") or ""),
            "kind": "视频" if meta.get("platform") else "",
            "model": str(meta.get("model") or "tiny"),
            "text": text,
            "status": "completed" if text else "failed",
            "step": "已完成" if text else "记录缺失",
            "progress": 100 if text else 0,
            "error": "" if text else "记录文件不完整",
            "file": str(txt_file),
            "created": int(meta_file.stat().st_mtime * 1000),
        }


_load_persisted()


def _watchdog() -> None:
    while True:
        time.sleep(10)
        now = time.time()
        with _LOCK:
            stuck = [j for j in _JOBS.values()
                     if j.get("status") == "running" and now - j.get("_start", now) > MAX_JOB_SECONDS]
        for j in stuck:
            _set(j, status="failed", step="失败",
                 error=f"提取超时（超过 {MAX_JOB_SECONDS // 60} 分钟，多为平台风控拦截）。请稍后重试或改用其他链接。")


def _persist(job: dict) -> None:
    """完成/失败后把记录落盘。"""
    if job.get("status") not in ("completed", "failed"):
        return
    out_dir = CAPTION_DIR / job["id"]
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        meta = {
            "id": job["id"], "url": job.get("url") or "", "title": job.get("title") or "",
            "author": job.get("author") or "", "platform": job.get("platform") or "",
            "model": job.get("model") or "tiny",
        }
        if job.get("status") == "completed":
            (out_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        else:
            (out_dir / "error.json").write_text(json.dumps(
                {**meta, "error": job.get("error") or ""}, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


threading.Thread(target=_watchdog, daemon=True).start()


def captions() -> list[dict]:
    with _LOCK:
        return [dict(v) for v in sorted(_JOBS.values(), key=lambda x: x["created"], reverse=True)[:30]]


def clear_captions(delete_files: bool = False) -> dict:
    """清空全部文案记录；可选同时删除本地文案文件（进行中的任务保留）。"""
    running_ids = set()
    with _LOCK:
        for jid in [k for k, v in _JOBS.items() if v.get("status") == "running"]:
            running_ids.add(jid)
        removed = 0
        for jid in [k for k in _JOBS if k not in running_ids]:
            _JOBS.pop(jid, None)
            removed += 1
    deleted = 0
    if delete_files and CAPTION_DIR.is_dir():
        for child in CAPTION_DIR.iterdir():
            if child.is_dir() and child.name not in running_ids:
                shutil.rmtree(child, ignore_errors=True)
                deleted += 1
    return {"ok": True, "removed": removed, "deleted": deleted}


def caption_delete(ids: list[str], delete_files: bool = False) -> dict:
    """按勾选的条目 ID 删除文案记录（进行中的任务保留）。"""
    want = {str(x) for x in (ids or [])}
    removed = 0
    with _LOCK:
        for jid in list(_JOBS):
            if str(jid) in want and _JOBS[jid].get("status") != "running":
                _JOBS.pop(jid, None)
                removed += 1
    deleted = 0
    if delete_files:
        for jid in want:
            d = CAPTION_DIR / jid
            if d.is_dir():
                shutil.rmtree(d, ignore_errors=True)
                deleted += 1
    return {"ok": True, "removed": removed, "deleted": deleted}


def _set(job: dict, **kw):
    with _LOCK:
        job.update(kw)


def _download_video(url: str, target: Path, referer: str, plat: str = ""):
    headers = {"User-Agent": g.UA, "Referer": referer}
    ck = g._cookie_text_for(plat) if plat else ""
    if ck:
        headers["Cookie"] = ck
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as r, open(target, "wb") as fh:
        while True:
            chunk = r.read(131072)
            if not chunk:
                break
            fh.write(chunk)


def _ytdlp_audio(url: str, target: Path, plat: str = "") -> bool:
    """用 yt-dlp 直接抓取最佳音轨（B站/YouTube 等 DASH 站点只有纯视频流，
    直接下载最高画质会得到没有音轨的 mp4，FFmpeg 抽音频必然失败）。
    与 _ytdlp_info 一致：带 Cookie 与匿名各试一次，避免浏览器 DPAPI 锁定导致整条链路失败。"""
    real_plat = g.platform_for(url)
    last_err = ""
    for extra in ([], ["-x", "--audio-format", "m4a"]):
        for use_cookie in (True, False):
            cmd = [
                str(g.ytdlp()), "-f", "bestaudio/best", *extra, "--no-playlist",
                "--no-check-certificates", "--user-agent", g.UA,
                "--add-header", "Accept-Language:zh-CN,zh;q=0.9,en;q=0.8",
                "-o", str(target.with_suffix("")), "--no-part", "--no-mtime",
            ]
            if use_cookie:
                g._apply_cookie(cmd, url)
            if real_plat == "youtube":
                cmd += ["--js-runtimes", f"node:{g.RUNTIME / 'node.exe'}"]
            cmd.append(url)
            code, _, err = g._run(cmd, timeout=240)
            for ext in ("", ".m4a", ".webm", ".mp3", ".opus", ".flac"):
                cand = target.with_suffix(ext)
                if cand.is_file() and cand.stat().st_size > 1024:
                    if cand != target:
                        cand.replace(target)
                    return True
            last_err = (err or "").strip()[-180:]
    raise RuntimeError(f"音轨下载失败：{last_err}")


def _transcribe(wav: Path, model: str, on_progress=None) -> str:
    """统一走 FunASR 本地中文转写（Whisper 模型已移除）。"""
    zhconv = None
    try:
        from zhconv import convert as zh_convert
        zhconv = zh_convert
    except Exception:
        pass
    from backend import funasr_asr
    segs = funasr_asr.transcribe(wav, "funasr", on_progress)
    return "\n".join(zhconv(str(s["text"]).strip(), "zh-cn") if zhconv else str(s["text"]).strip()
                     for s in segs if str(s["text"]).strip())


def _finish_caption(job: dict, *, url: str, plat: str, title: str, author: str,
                    caption: str, transcript: str, model: str, has_fmt: bool,
                    info_id: str = "") -> None:
    chunks = [f"标题：{title}"]
    if author:
        chunks.append(f"作者：{author}")
    chunks.append("")
    if transcript:
        chunks.append("--- 配文 ---")
        chunks.append(caption)
        chunks.append("")
        chunks.append("--- 口播文案 ---")
        chunks.append(transcript)
    else:
        chunks.append("--- 文案 ---")
        chunks.append(caption)
    if not transcript and has_fmt and model and model != "off":
        chunks.append("")
        chunks.append("（未获取到可用口播转写，以上为作品配文）")
        if job.get("note"):
            chunks.append(job["note"])
    text = "\n".join(chunks)
    out_dir = CAPTION_DIR / job["id"]
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "transcript.txt").write_text(text, encoding="utf-8")
    (out_dir / "meta.json").write_text(json.dumps({
        "id": info_id, "title": title, "author": author,
        "platform": plat, "url": url, "model": model,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    _set(job, text=text, file=str(out_dir / "transcript.txt"),
         status="completed", step="已完成", progress=100)


def _wx_resolve_share(url: str) -> dict:
    """调用本机视频号引擎解析 sph 分享链接（需已在微信中打开视频号页面）。"""
    from backend import wx_dl
    payload = json.dumps({"urls": [url]}).encode("utf-8")
    req = urllib.request.Request(
        "http://127.0.0.1:2025/api/search/share/resolve",
        data=payload, headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.loads(r.read().decode("utf-8"))
    res = (data.get("data") or {})
    items = res.get("resolved") or []
    if items:
        return items[0]
    fails = res.get("failed") or []
    err = fails[0].get("error") if fails else "未知错误"
    if "no_ready_client" in str(err):
        raise RuntimeError(
            "视频号分享链接需由监听中的视频号页面解析。请先「启动监听」并在微信里打开一次视频号，"
            "或直接在「视频号 → 浏览记录」上点「提取文案」。"
        )
    raise RuntimeError(f"视频号分享链接解析失败：{err}")


def _frame_vector(video: Path) -> list[float] | None:
    """取视频 3 个时间点的低分辨率色彩向量，用于核对是否同一条视频。"""
    try:
        import cv2
        from backend import subtitle
        dur = subtitle.probe_duration(video)
        ff = str(g.ffmpeg())
        vecs = []
        for frac in (0.15, 0.5, 0.8):
            from backend import procs
            code, raw_out, _ = procs.run([ff, "-hide_banner", "-loglevel", "error", "-ss", str(dur * frac),
                                          "-i", str(video), "-frames:v", "1", "-vf", "scale=24:24",
                                          "-f", "image2pipe", "-vcodec", "mjpeg", "-"],
                                         timeout=40, text=False)
            if code != 0 or not raw_out:
                continue
            im = cv2.imdecode(np.frombuffer(raw_out, dtype=np.uint8), cv2.IMREAD_COLOR)
            if im is not None:
                small = cv2.resize(im, (8, 8)).astype(np.float32).mean(axis=2).ravel()
                vecs.append(small / (np.linalg.norm(small) + 1e-6))
        if not vecs:
            return None
        avg = np.mean(vecs, axis=0)
        return (avg / (np.linalg.norm(avg) + 1e-6)).tolist()
    except Exception:
        return None


def _cover_vector(url: str) -> list[float] | None:
    if not url:
        return None
    try:
        import cv2
        req = urllib.request.Request(url, headers={"User-Agent": g.UA})
        with urllib.request.urlopen(req, timeout=15) as r:
            data = r.read(2_000_000)
        im = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
        if im is None:
            return None
        small = cv2.resize(im, (8, 8)).astype(np.float32).mean(axis=2).ravel()
        return (small / (np.linalg.norm(small) + 1e-6)).tolist()
    except Exception:
        return None


def _verify_video_identity(mp4: Path, expect: dict) -> tuple[bool, str]:
    """核对下载到的解密视频是否确为用户点击的那一条（防止自动播放切视频后串文案）。

    时长是最强信号：时长一致但体积差异巨大时，只是微信 CDN 下发了低码率版本
    （同一视频时长/封面完全一致，实测 160MB 预期 vs 17MB 低码率），绝不因体积判串。
    """
    if not expect:
        return True, ""
    from backend import subtitle
    dur = subtitle.probe_duration(mp4)
    exp_dur = float(expect.get("duration") or 0)
    if exp_dur > 10000:  # 浏览记录为毫秒
        exp_dur /= 1000.0
    dur_ok: bool | None = None  # None=无法比对（无时长信息）
    if exp_dur > 1 and dur > 0:
        if abs(dur - exp_dur) / exp_dur > 0.22:
            return False, f"时长不符（实际 {dur:.1f}s / 预期 {exp_dur:.1f}s）"
        dur_ok = True
    exp_size = float(expect.get("size") or 0)
    real_size = float(mp4.stat().st_size)
    size_mismatch = exp_size > 10000 and abs(real_size - exp_size) / exp_size > 0.3
    if size_mismatch and dur_ok is not True:
        # 时长无法比对时，体积异常才需要封面佐证：一致放行、不符判串、无封面保守拒绝
        cover = str(expect.get("cover") or "")
        if cover:
            cv1, cv2 = _cover_vector(cover), _frame_vector(mp4)
            if cv1 and cv2:
                sim = float(np.dot(np.array(cv1, dtype=np.float32), np.array(cv2, dtype=np.float32)))
                if sim >= 0.72:
                    return True, ""
                return False, f"封面画面不符（相似度 {sim:.2f}）"
        return False, f"体积不符（实际 {int(real_size)} / 预期 {int(exp_size)}）"
    cover = str(expect.get("cover") or "")
    if cover:
        cv1, cv2 = _cover_vector(cover), _frame_vector(mp4)
        if cv1 and cv2:
            sim = float(np.dot(np.array(cv1, dtype=np.float32), np.array(cv2, dtype=np.float32)))
            if sim < 0.72:
                return False, f"封面画面不符（相似度 {sim:.2f}）"
    return True, ""


def _run_wx_caption(job: dict, target: str, model: str, share: bool = False) -> None:
    """视频号文案提取：严格按点击的视频 ID/封面核对配对，再字幕优先提取文案。"""
    from backend import wx_dl
    from backend import subtitle
    _set(job, step="解析视频号…", progress=5, _start=time.time())
    title = ""
    author = ""
    video_url = ""
    key = ""
    vid = ""
    expect = dict(job.get("expect") or {})
    row = None
    if share:
        item = _wx_resolve_share(target)
        title = str(item.get("title") or item.get("description") or "视频号作品")
        author = str(item.get("authorName") or item.get("author") or "")
        video_url = str(item.get("videoUrl") or item.get("url") or "")
        key = str(item.get("decodeKey") or item.get("decryptKey") or item.get("key") or "")
        vid = str(item.get("id") or item.get("videoId") or "")
    else:
        vid = target.strip()
        row = next((r for r in wx_dl._browse_rows() if str(r.get("id")) == vid), None)
        if row:
            title = str(row.get("title") or "视频号作品")
            author = str(row.get("author") or "")
            video_url = str(row.get("video_url") or "")
            key = str(row.get("decrypt_key") or "")
            expect = {
                "id": vid, "title": title,
                "cover": str(row.get("cover_url") or ""),
                "duration": row.get("duration") or 0,
                "size": row.get("size") or 0,
                **expect,
            }
        else:
            raise RuntimeError("浏览记录中未找到该视频，请重新播放后重试")

    _set(job, title=title[:160], author=author, platform="weixin", kind="视频", step="校验链接与密钥…", progress=12)

    def build_cands() -> list[dict]:
        wx_dl.sync_pairs()
        out = []
        if video_url and key and not wx_dl._bad_since(video_url, key):
            out.append({"id": vid, "title": title, "url": video_url, "key": str(key)})
        all_cands = wx_dl.candidates(vid)
        strict = [c for c in all_cands if c.get("id") == vid or (title and c.get("title") == title)]
        loose = [c for c in all_cands if c not in strict and not c.get("id")]
        out.extend(strict[:12])
        out.extend(loose[:6])
        return out

    cands = build_cands()

    out_dir = CAPTION_DIR / job["id"]
    out_dir.mkdir(parents=True, exist_ok=True)
    mp4 = out_dir / "video.mp4"
    transcript = ""
    source = ""
    chosen = None
    last_reason = ""
    if model and model != "off":
        tried = set()
        checked = 0
        probe_ok = False
        # 先用 32 字节 Range 探测筛掉失效配对，避免对每组过期密钥都整包下载几十 MB
        # 若第一轮全部探测失败，再重扫一次快照/浏览记录，应对微信 60 秒刷新窗口
        for round_idx in range(2):
            if round_idx:
                cands = build_cands()
            for c in cands[:18]:
                u, k = c.get("url", ""), str(c.get("key", ""))
                if not u or not k or (u, k) in tried:
                    continue
                tried.add((u, k))
                checked += 1
                try:
                    _set(job, step=f"校验链接与密钥（{checked}）…", progress=14)
                    if not wx_dl.probe_pair(u, k):
                        last_reason = "链接与一次性密钥已过期"
                        continue
                    probe_ok = True
                    _set(job, step=f"下载并核对原片（{checked}）…", progress=16)
                    wx_dl.download_to_file(u, k, mp4)
                    ok, reason = _verify_video_identity(mp4, expect)
                    if ok:
                        chosen = c
                        break
                    last_reason = reason
                    mp4.unlink(missing_ok=True)
                except Exception as e:
                    last_reason = str(e)[-120:]
                    mp4.unlink(missing_ok=True)
            if chosen is not None or probe_ok or not cands:
                break
        if chosen is None:
            if probe_ok and last_reason and "文件头" not in last_reason:
                note = f"视频与文案核对失败（{last_reason}），请在微信重新播放该条后再提取"
            else:
                note = "链接与一次性密钥已过期，请在微信重新播放该视频后立即提取（微信约 60 秒刷新一次密钥）"
            _set(job, step="转写受限，返回配文", note=note)
        else:
            try:
                def on_tp(step_text: str, pct: int):
                    _set(job, step=f"{source or '本地识别'} · {step_text}", progress=40 + int(pct * 0.55))
                _set(job, step="字幕优先提取文案…", progress=40)
                transcript, source = subtitle.extract_text(mp4, model, on_tp)
                _set(job, step=f"已完成（{source}）", progress=98)
            except Exception as exc:
                _set(job, step="转写受限，返回配文", note=f"口播转写未完成：{str(exc)[-200:]}")
            finally:
                mp4.unlink(missing_ok=True)
    if source:
        _set(job, model=f"{model} · {source}")
    _finish_caption(job, url=target, plat="weixin", title=title, author=author,
                    caption=title, transcript=transcript, model=model,
                    has_fmt=True, info_id=vid)


def _run(job: dict, raw_url: str, model: str):
    try:
        _set(job, step="解析链接…", _start=time.time())
        raw = str(raw_url or "").strip()
        if raw.startswith("wx://"):
            _run_wx_caption(job, raw[5:], model, share=False)
            return
        url = g.extract_url(raw)
        if "weixin.qq.com/sph/" in url or "channels.weixin.qq.com/finder-preview" in url:
            _run_wx_caption(job, url, model, share=True)
            return
        plat = g.platform_for(url)
        if plat == "douyin":
            info = g._parse_douyin(url)
        elif plat == "kuaishou":
            info = g._parse_kuaishou(url)
        elif plat == "xhs":
            info = g._parse_xhs(url)
        else:
            info = g._ytdlp_result(g._ytdlp_info(url), url)
        title = str(info.get("title") or "未命名作品")
        author = str(info.get("author") or "")
        caption = title
        is_note = "/note/" in url or "图文" in title
        _set(job, title=title[:160], author=author, platform=plat,
             kind="图文笔记" if is_note else "视频", step="解析完成")

        fmts = info.get("formats") or []
        # 口播只需要声音：优先选带音轨的直链；B站/YouTube 等 DASH 站点
        # 的高画质格式普遍无音轨，必须走 yt-dlp bestaudio 单独取音轨。
        fmt = next((f for f in fmts if f.get("directUrl") and f.get("hasAudio")), None)
        use_ytdlp_audio = plat in ("bilibili", "youtube") or fmt is None
        transcript = ""
        if model and model != "off" and not is_note:
            out_dir = CAPTION_DIR / job["id"]
            out_dir.mkdir(parents=True, exist_ok=True)
            mp4 = out_dir / "video.mp4"
            audio = out_dir / "audio_src"
            wav = out_dir / "audio.wav"
            try:
                if use_ytdlp_audio:
                    _set(job, step="提取最佳音轨…", progress=8)
                    _ytdlp_audio(url, audio, plat)
                    src = audio
                else:
                    _set(job, step="下载原片…", progress=8)
                    referer = {
                        "douyin": "https://www.douyin.com/",
                        "kuaishou": "https://www.kuaishou.com/",
                        "xhs": "https://www.xiaohongshu.com/",
                    }.get(plat, "https://www.bilibili.com/")
                    _download_video(fmt["directUrl"], mp4, referer, plat)
                    src = mp4
                from backend import subtitle
                source = ""
                def on_tp(step_text: str, pct: int):
                    _set(job, step=f"{source or '本地识别'} · {step_text}", progress=35 + int(pct * 0.6))
                if src == mp4:
                    _set(job, step="检测字幕轨道…", progress=35)
                    transcript, source = subtitle.extract_text(mp4, model, on_tp)
                else:
                    code, _, err = g._run([
                        str(g.ffmpeg()), "-y", "-i", str(src),
                        "-vn", "-ac", "1", "-ar", "16000", str(wav),
                    ], timeout=180)
                    if code == 0 and wav.is_file():
                        _set(job, step=f"本地转写（{model}）…", progress=45)
                        transcript = _transcribe(wav, model, on_tp)
                        source = f"本地转写（{model}）"
                    else:
                        _set(job, note=f"音频提取失败（FFmpeg exit={code}）：{err[-180:]}")
                if source:
                    _set(job, model=f"{model} · {source}", progress=98)
                for p in (mp4, audio, wav):
                    p.unlink(missing_ok=True)
                for p in out_dir.glob("audio_src.*"):
                    p.unlink(missing_ok=True)
            except Exception as exc:
                # 转写失败时仍返回配文，不中断整个流程
                _set(job, step="转写受限，返回配文", note=f"口播转写未完成：{str(exc)[-200:]}")
                transcript = ""

        _finish_caption(job, url=url, plat=plat, title=title, author=author,
                        caption=caption, transcript=transcript, model=model,
                        has_fmt=bool(fmt), info_id=str(info.get("id") or ""))
    except Exception as exc:
        _set(job, status="failed", step="失败", error=str(exc)[-600:])
    finally:
        _persist(job)


def _run_local(job: dict, src: Path, model: str) -> None:
    """本地音视频转文字：内嵌字幕 → 画面字幕 OCR → 本地 faster-whisper。"""
    try:
        if not src.is_file():
            raise FileNotFoundError(f"本地文件不存在：{src}")
        from backend import subtitle
        _set(job, step="检测字幕轨道…", progress=5)

        def on_tp(step, pct):
            _set(job, step=step, progress=5 + int((pct or 0) * 0.9))

        transcript, source = subtitle.extract_text(src, model, on_tp)
        out_dir = CAPTION_DIR / job["id"]
        out_dir.mkdir(parents=True, exist_ok=True)
        text = f"标题：{job['title']}\n\n--- 口播文案（{source}）---\n{transcript}"
        txt_file = out_dir / "transcript.txt"
        txt_file.write_text(text, encoding="utf-8")
        (out_dir / "meta.json").write_text(json.dumps({
            "id": job["id"], "title": job["title"], "author": "",
            "platform": "本地", "url": "", "model": f"{model} · {source}",
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        _set(job, text=text, model=f"{model} · {source}",
             file=str(txt_file), status="completed", step=f"已完成（{source}）", progress=100)
    except Exception as exc:
        _set(job, status="failed", step="失败", error=str(exc)[-600:])
    finally:
        _persist(job)


def start_local_caption(path: str, title: str = "", model: str = "tiny") -> dict:
    src = Path(path)
    name = str(title or src.name or "本地音视频").strip()
    job = {
        "id": f"c{int(time.time() * 1000)}_{threading.get_ident() % 1000}",
        "url": "", "title": name, "author": "", "platform": "本地", "kind": "本地文件",
        "model": model, "text": "", "status": "running", "step": "排队中", "progress": 0,
        "error": "", "file": "", "created": int(time.time() * 1000),
        "_start": time.time(),
    }
    with _LOCK:
        _JOBS[job["id"]] = job
    threading.Thread(target=_run_local, args=(job, src, model), daemon=True).start()
    return dict(job)


def start_caption(url: str, model: str = "tiny", expect: dict | None = None) -> dict:
    job = {
        "id": f"c{int(time.time() * 1000)}_{threading.get_ident() % 1000}",
        "url": url, "title": "", "author": "", "platform": "", "kind": "",
        "model": model, "text": "", "status": "running", "step": "排队中", "progress": 0,
        "error": "", "file": "", "created": int(time.time() * 1000),
        "expect": expect or {}, "_start": time.time(),
    }
    with _LOCK:
        _JOBS[job["id"]] = job
    threading.Thread(target=_run, args=(job, url, model), daemon=True).start()
    return dict(job)
