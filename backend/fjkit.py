"""拾影·集流 —— 剪辑工作台内核（六大板块，全本机实现）。

覆盖：混剪 / 调整 / 字幕 / 转换 / 音频 / 审片。
仅依赖本机 ffmpeg + numpy/cv2/Pillow/PyMuPDF，算法独立实现，不复制 GPL 源码。
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import random
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import numpy as np

from backend import guanliu as g
from backend import subkit as sk

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
OUT_DIR = DATA / "fjkit" / "output"
TASKS_FILE = DATA / "fjkit" / "tasks.json"
FFMPEG = ROOT / "runtime" / "ffmpeg.exe"
FFPROBE = ROOT / "runtime" / "ffprobe.exe"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

MODULES = [
    {"id": "montage", "name": "混剪", "desc": "穿插 / 首尾相接、顺序 / 乱序、看镜头取段、节奏与跳过废片、模糊背景 / 黑边、静音导出"},
    {"id": "filter", "name": "调整", "desc": "去停顿去口误、响度归一化、黑帧定格检测与镜头列表"},
    {"id": "subtitle", "name": "字幕", "desc": "本地提取口播与字幕（FunASR），导出 TXT / SRT / ASS"},
    {"id": "convert", "name": "转换", "desc": "视频格式与画面比例、PDF 转图片/拆页/合并、图片转格式与压缩"},
    {"id": "miyin", "name": "音频", "desc": "提取音轨、音量统一（-14 LUFS）、多级降噪、本地人声/配乐分离，输出 MP3/WAV/M4A/FLAC/OGG/AAC"},
    {"id": "review", "name": "审片", "desc": "批量逐条音画质检 + 合规词扫描，竖屏/横屏与「可以发 / 要你看」结论"},
]

_LOCK = threading.Lock()
_TASKS: list[dict] = []


def _load():
    global _TASKS
    try:
        if TASKS_FILE.is_file():
            d = json.loads(TASKS_FILE.read_text(encoding="utf-8-sig"))
            if isinstance(d, list):
                _TASKS = d
    except Exception:
        pass
    for t in _TASKS:
        if t.get("status") == "running":
            t["status"] = "failed"
            t["error"] = "进程重启导致任务中断，请重试"


def _save():
    try:
        TASKS_FILE.parent.mkdir(parents=True, exist_ok=True)
        TASKS_FILE.write_text(json.dumps(_TASKS, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass


_load()


def _set(t: dict, **kw):
    with _LOCK:
        t.update(kw)
    _save()


MEDIA_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".mp3", ".wav", ".m4a", ".flac", ".ogg", ".aac"}


def fj_scan_dir(dir_path: str = "") -> dict:
    """从素材目录扫描本地音视频（对齐非剪「拖入素材目录」）。"""
    p = Path(str(dir_path or "").strip().strip('"'))
    if not p.is_dir():
        return {"ok": False, "error": "目录不存在", "files": [], "dir": str(p)}
    found = []
    for f in sorted(p.iterdir(), key=lambda x: x.name.lower()):
        if f.is_file() and f.suffix.lower() in MEDIA_EXTS:
            try:
                found.append({"name": f.name, "path": str(f), "size": f.stat().st_size})
            except Exception:
                pass
    return {"ok": True, "dir": str(p), "files": found, "count": len(found)}


def fj_status() -> dict:
    with _LOCK:
        return {"ok": True, "modules": MODULES, "outDir": str(OUT_DIR), "tasks": [dict(x) for x in _TASKS]}


def fj_selftest(payload=None) -> dict:
    """自检：常驻内核当前能否正常拉起外部程序（ffmpeg -version）。

    用于快速区分「功能逻辑错误」与「宿主环境临时阻断外部程序调用」。
    """
    from backend import procs
    mode = str((payload or {}).get("mode") or "version")
    out_dir = OUT_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    up_dir = DATA / "fjkit" / "uploads"
    vids = sorted(up_dir.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
    src = str(vids[0]) if vids else None
    if mode == "version":
        cmd = [str(FFMPEG), "-version"]
    elif mode == "null" and src:
        cmd = [str(FFMPEG), "-y", "-hide_banner", "-loglevel", "error", "-i", src, "-f", "null", "-"]
    elif mode == "copy" and src:
        cmd = [str(FFMPEG), "-y", "-hide_banner", "-loglevel", "error", "-i", src, "-c", "copy", str(out_dir / "st_copy.mp4")]
    elif mode == "wav" and src:
        cmd = [str(FFMPEG), "-y", "-hide_banner", "-loglevel", "error", "-i", src, "-vn", "-acodec", "pcm_s16le", str(out_dir / "st.wav")]
    elif mode == "x264" and src:
        cmd = [str(FFMPEG), "-y", "-hide_banner", "-loglevel", "error", "-i", src, "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", str(out_dir / "st_x264.mp4")]
    else:
        return {"ok": False, "code": -1, "err": f"模式不可用: {mode}"}
    code, out, err = procs.run(cmd, timeout=180, retries=0)
    return {"ok": code == 0, "code": code, "mode": mode, "err": (err or "")[:200]}


def fj_clear(delete_files: bool = False) -> dict:
    with _LOCK:
        n = len(_TASKS)
        files = [t.get("out") for t in _TASKS if t.get("out")] if delete_files else []
        _TASKS.clear()
    _save()
    deleted = 0
    if delete_files:
        for fp in files:
            try:
                p = Path(fp)
                if p.is_file() and OUT_DIR in p.parents:
                    p.unlink()
                    deleted += 1
            except Exception:
                pass
    return {"ok": True, "removed": n, "deleted": deleted}


def fj_delete(ids: list[str], delete_files: bool = False) -> dict:
    """按勾选的任务 ID 删除，避免一次清空全部。"""
    want = {str(x) for x in (ids or [])}
    with _LOCK:
        keep = [t for t in _TASKS if str(t.get("id")) not in want]
        files = [t.get("out") for t in _TASKS
                 if str(t.get("id")) in want and t.get("out")] if delete_files else []
        n = len(_TASKS) - len(keep)
        _TASKS[:] = keep
    _save()
    deleted = 0
    if delete_files:
        for fp in files:
            try:
                p = Path(fp)
                if p.is_file() and OUT_DIR in p.parents:
                    p.unlink()
                    deleted += 1
            except Exception:
                pass
    return {"ok": True, "removed": n, "deleted": deleted}


def _run(cmd: list[str], timeout: int = 7200) -> tuple[int, str, str]:
    from backend import procs
    return procs.run(cmd, timeout=timeout)


def _run_progress(cmd: list[str], duration: float, on_progress,
                  p0: int = 5, p1: int = 95, timeout: int = 7200) -> tuple[int, str, str]:
    """用 FFmpeg -progress pipe:1 实时回报进度，避免长转码一直停在固定百分比。

    命中宿主阻断（rc=5/-1 且无 stderr）时回退 procs.run 自愈通道。
    """
    if duration <= 0 or on_progress is None:
        return _run(cmd, timeout)
    cmd = [str(FFMPEG), "-hide_banner", "-nostats", "-loglevel", "error",
           "-progress", "pipe:1", *cmd[1:]]
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             stdin=subprocess.DEVNULL, text=True, encoding="utf-8",
                             errors="ignore", creationflags=CREATE_NO_WINDOW)
    except Exception:
        return _run(cmd, timeout)
    last = -1
    try:
        for line in (p.stdout or []):
            line = line.strip()
            if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
                try:
                    sec = int(line.split("=", 1)[1]) / 1_000_000.0
                    pct = p0 + int(min(1.0, max(0.0, sec / duration)) * (p1 - p0))
                    if pct > last:
                        on_progress("转码中…", pct)
                        last = pct
                except Exception:
                    pass
            elif line == "progress=end":
                break
        err = p.stderr.read() or "" if p.stderr else ""
        p.wait(timeout=30)
        if p.returncode == 0:
            return 0, "", err
        if p.returncode in (5, -1) and not err.strip():
            return _run(cmd, timeout)
        return p.returncode, "", err
    except Exception:
        try:
            p.kill()
        except Exception:
            pass
        return _run(cmd, timeout)


def _probe(video: Path) -> dict:
    return sk.probe_video(video)


def _sec(ts: str) -> float:
    try:
        return float(ts)
    except (TypeError, ValueError):
        return 0.0


def _norm_files(files) -> list[Path]:
    if isinstance(files, str):
        files = [files]
    out = []
    for x in (files or []):
        p = Path(str(x).strip().strip('"'))
        if p.is_file():
            out.append(p)
    return out


def _out_dir(t: dict | None = None) -> Path:
    """支持自定义导出目录（非剪「拖入导出目录」），默认落到应用工作台输出目录。"""
    d = str((t or {}).get("exportDir") or "").strip().strip('"')
    if d:
        p = Path(d)
        try:
            p.mkdir(parents=True, exist_ok=True)
            if p.is_dir():
                return p
        except Exception:
            pass
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    return OUT_DIR


def _stem(path: Path, tag: str, out_dir: Path | None = None) -> Path:
    target = out_dir or OUT_DIR
    target.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r'[\\/:*?"<>|\r\n\t]', "_", path.stem)[:50]
    base = target / f"{safe}_{tag}"
    n = 1
    while base.exists() or (target / f"{safe}_{tag}({n})").exists():
        base = target / f"{safe}_{tag}({n})"
        n += 1
        if n > 99:
            break
    return base


def _fill_filter(fill: str) -> tuple[list[str], str]:
    """画面填充：模糊背景 / 黑边，统一为 9:16 竖屏 1080x1920。"""
    if fill == "blur":
        return ([], "[0:v]split=2[bg][fg];"
                    "[bg]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=18:4[bgb];"
                    "[fg]scale=1080:1920:force_original_aspect_ratio=decrease[fgs];"
                    "[bgb][fgs]overlay=(W-w)/2:(H-h)/2,scale=trunc(iw/2)*2:trunc(ih/2)*2[v]")
    if fill == "black":
        return ([], "scale=1080:1920:force_original_aspect_ratio=decrease,"
                    "pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=black,"
                    "scale=trunc(iw/2)*2:trunc(ih/2)*2")
    return ([], "scale=trunc(iw/2)*2:trunc(ih/2)*2")


def _concat(items: list[Path], out: Path, crf: int = 20,
            mute: bool = False, fill: str = "keep") -> Path:
    """统一编码后无损拼接，避免不同片源参数不一致导致 concat 失败。"""
    tmp = f"{time.strftime('%Y%m%d%H%M%S')}_{threading.get_ident()}"
    work = out.parent / "_tmp" / tmp
    work.mkdir(parents=True, exist_ok=True)
    audio_args = [] if mute else ["-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2"]
    try:
        normalized = []
        for i, f in enumerate(items):
            mid = work / f"n{i:03d}.mp4"
            extra, fc = _fill_filter(fill)
            cmd = [str(FFMPEG), "-y", "-hide_banner", "-loglevel", "error"] + extra
            cmd += ["-i", str(f)]
            if fill == "blur":
                cmd += ["-filter_complex", fc, "-map", "[v]"]
                if not mute:
                    cmd += ["-map", "0:a?"]
            else:
                cmd += ["-vf", fc]
            cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-pix_fmt", "yuv420p"]
            cmd += audio_args
            if mute:
                cmd += ["-an"]
            cmd += [str(mid)]
            code, _, err = _run(cmd)
            if code != 0:
                raise RuntimeError(f"统一片源失败：{f.name} {(err or '')[-200:]}")
            normalized.append(mid)
        lst = work / "list.txt"
        lst.write_text("".join(f"file '{str(p).replace(chr(92), '/').replace(chr(39), chr(39)+chr(92)+chr(39)+chr(39))}'\n" for p in normalized),
                       encoding="utf-8")
        code, _, err = _run([str(FFMPEG), "-y", "-hide_banner", "-loglevel", "error", "-f", "concat",
                             "-safe", "0", "-i", str(lst), "-c", "copy", "-movflags", "+faststart", str(out)])
        if code != 0 or not out.is_file():
            raise RuntimeError(f"拼接失败：{(err or '')[-300:]}")
        return out
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _xfade_concat(items: list[Path], out: Path, transition: str = "fade",
                  td: float = 0.6, crf: int = 20, mute: bool = False,
                  fill: str = "keep") -> Path:
    """多片段统一规格后，用 FFmpeg xfade / acrossfade 加转场合成。

    支持 fade（叠化）、fadeblack（黑场淡变）、slideleft（左滑推入）、
    wipeleft（横向擦除）、smoothleft（平滑推进）等 FFmpeg 内置转场。
    """
    allowed = {"fade", "fadeblack", "fadewhite", "slideleft", "slideright",
               "wipeleft", "wiperight", "smoothleft", "smoothright",
               "circlecrop", "rectcrop", "distance"}
    tr = transition if transition in allowed else "fade"
    infos = [_probe(p) for p in items]
    if fill in ("blur", "black"):
        w, h = 1080, 1920
    else:
        w = max(64, min((max(64, i["width"]) // 2) * 2 for i in infos))
        h = max(64, min((max(64, i["height"]) // 2) * 2 for i in infos))
    shortest = min(max(0.3, i["duration"] or 3.0) for i in infos)
    d = max(0.15, min(float(td or 0.6), shortest * 0.4, 2.0))
    fps = 30

    cmd = [str(FFMPEG), "-y", "-hide_banner", "-loglevel", "error"]
    vin = ain = 0
    v_idx: list[int] = []
    a_idx: list[int] = []
    for p, inf in zip(items, infos):
        cmd += ["-i", str(p)]
        v_idx.append(vin)
        vin += 1
        if not mute:
            if inf.get("has_audio"):
                a_idx.append(ain)
                ain += 1
            else:
                cmd += ["-f", "lavfi", "-t", f"{max(0.3, inf['duration'] or 3.0):.3f}",
                        "-i", "anullsrc=r=48000:cl=stereo"]
                a_idx.append(ain)
                ain += 1

    fc: list[str] = []
    durs = [max(0.25, inf["duration"] or 3.0) for inf in infos]
    for i in range(len(items)):
        src = f"[{v_idx[i]}:v]"
        if fill == "blur":
            fc.append(f"{src}split=2[bg{i}][fg{i}];"
                      f"[bg{i}]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},boxblur=18:4[bgb{i}];"
                      f"[fg{i}]scale={w}:{h}:force_original_aspect_ratio=decrease[fgs{i}];"
                      f"[bgb{i}][fgs{i}]overlay=(W-w)/2:(H-h)/2,fps={fps},format=yuv420p,"
                      f"trim=duration={durs[i]:.3f},setpts=PTS-STARTPTS[v{i}]")
        else:
            fc.append(f"{src}scale={w}:{h}:force_original_aspect_ratio=decrease,"
                      f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black,fps={fps},format=yuv420p,"
                      f"trim=duration={durs[i]:.3f},setpts=PTS-STARTPTS[v{i}]")
        if not mute:
            fc.append(f"[{a_idx[i]}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                      f"apad,atrim=duration={durs[i]:.3f},asetpts=PTS-STARTPTS[a{i}]")
    offset = max(0.0, durs[0] - d)
    vcur, acur = "v0", "a0"
    for i in range(1, len(items)):
        vout, aout = f"vx{i}", f"ax{i}"
        fc.append(f"[{vcur}][v{i}]xfade=transition={tr}:duration={d:.3f}:offset={offset:.3f}[{vout}]")
        if not mute:
            fc.append(f"[{acur}][a{i}]acrossfade=d={d:.3f}:c1=tri:c2=tri[{aout}]")
        vcur, acur = vout, aout
    if mute:
        fc.append(f"[{vcur}]format=yuv420p[vout]")
        cmd += ["-filter_complex", ";".join(fc), "-map", "[vout]", "-an",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-pix_fmt", "yuv420p",
                "-movflags", "+faststart", str(out)]
    else:
        fc.append(f"[{vcur}]format=yuv420p[vout];[{acur}]aresample=48000[aout]")
        cmd += ["-filter_complex", ";".join(fc), "-map", "[vout]", "-map", "[aout]",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(out)]
    code, _, err = _run(cmd)
    if code != 0 or not out.is_file():
        raise RuntimeError(f"转场合成失败：{(err or '')[-400:]}")
    return out


def _cut_segment(src: Path, start: float, end: float, out: Path, lossless: bool = True,
                 mute: bool = False) -> Path:
    dur = max(0.1, end - start)
    cmd = [str(FFMPEG), "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{start:.3f}",
           "-i", str(src), "-t", f"{dur:.3f}"]
    if lossless and not mute:
        cmd += ["-c", "copy", "-avoid_negative_ts", "make_zero"]
    else:
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"]
        cmd += (["-an"] if mute else ["-c:a", "aac", "-b:a", "128k"])
    cmd += ["-movflags", "+faststart", str(out)]
    code, _, err = _run(cmd)
    if code != 0 or not out.is_file():
        raise RuntimeError(f"切分失败：{(err or '')[-300:]}")
    return out


# ---------------- 分割 ----------------
def _scene_times(video: Path, threshold: float = 0.30) -> list[float]:
    code, _, err = _run([str(FFMPEG), "-hide_banner", "-nostats", "-i", str(video),
                         "-vf", f"select='gt(scene,{threshold})',showinfo", "-f", "null", "-"])
    if code != 0:
        return []
    ts = [float(m.group(1)) for m in re.finditer(r"pts_time:([0-9.]+)", err)]
    return sorted(set(round(x, 3) for x in ts))


def _silence_midpoints(video: Path, noise: float = -35.0, min_dur: float = 0.4) -> list[float]:
    code, _, err = _run([str(FFMPEG), "-hide_banner", "-nostats", "-i", str(video),
                         "-af", f"silencedetect=noise={noise}dB:d={min_dur}", "-f", "null", "-"])
    if code != 0:
        return []
    starts: list[float] = []
    mids = []
    for line in err.splitlines():
        a = re.search(r"silence_start:\s*([0-9.]+)", line)
        b = re.search(r"silence_end:\s*([0-9.]+)", line)
        if a:
            starts.append(float(a.group(1)))
        elif b and starts:
            s = starts.pop(0)
            mids.append(round((s + float(b.group(1))) / 2, 3))
    return mids


# ---------------- 混剪（对齐非剪：穿插 / 首尾相接 / 镜头分析 / 跳过废片 / 画面填充 / 静音） ----------------
def _bad_spans(video: Path, ratio: float = 0.6) -> list[tuple[float, float]]:
    """检测黑屏、定格与长静音废片段（仅分析前 ratio 比例时长，默认 60%）。"""
    info = _probe(video)
    limit = max(1.0, info["duration"] * max(0.2, min(1.0, ratio))) if info["duration"] > 0 else 0
    tpart = ["-t", f"{limit:.2f}"] if limit else []
    code, _, err = _run([str(FFMPEG), "-hide_banner", "-nostats", "-i", str(video)] + tpart +
                        ["-filter_complex", "blackdetect=d=0.35:pix_th=0.10,freezedetect=n=-60dB:d=0.7,"
                                           "silencedetect=noise=-42dB:d=0.7", "-f", "null", "-"])
    spans: list[tuple[float, float]] = []
    if code == 0:
        for a, b in re.findall(r"black_start:([0-9.]+).*?black_end:([0-9.]+)", err):
            spans.append((float(a), float(b)))
        for a, b in re.findall(r"freeze_start:([0-9.]+).*?freeze_end:([0-9.]+)", err):
            spans.append((float(a), float(b)))
        sil_start: list[float] = []
        for line in err.splitlines():
            m1 = re.search(r"silence_start:\s*([0-9.]+)", line)
            m2 = re.search(r"silence_end:\s*([0-9.]+)", line)
            if m1:
                sil_start.append(float(m1.group(1)))
            elif m2 and sil_start:
                spans.append((sil_start.pop(0), float(m2.group(1))))
    return sorted(spans)


def _in_bad(t: float, spans: list[tuple[float, float]]) -> bool:
    return any(a <= t <= b for a, b in spans)


def fj_analyze(files: list[str], analyzeRatio: float = 0.6, skipBad: bool = True) -> dict:
    """镜头分析预览：给出可合成片段数与每个素材的时长、分辨率、镜头切点、废片段。"""
    items = []
    total = 0
    ratio = max(0.2, min(1.0, float(analyzeRatio or 0.6)))
    for f in _norm_files(files):
        info = _probe(f)
        d = float(info.get("duration") or 0)
        shots = _scene_times(f, 0.30)[:200] if d > 0 else []
        bad = _bad_spans(f, ratio) if skipBad else []
        usable = max(0.0, d - sum(max(0.0, b - a) for a, b in bad))
        total += max(1, int(usable // 3.0)) if usable >= 1.0 else 0
        items.append({"name": f.name, "path": str(f), "duration": round(d, 2),
                      "width": info.get("width"), "height": info.get("height"),
                      "shots": len(shots), "badSpans": [[round(a, 2), round(b, 2)] for a, b in bad[:20]],
                      "orientation": "竖屏" if (info.get("height") or 0) > (info.get("width") or 0) else "横屏"})
    return {"ok": True, "files": items, "count": total, "analyzeRatio": ratio}


def _do_montage(t: dict, on_progress):
    files = _norm_files(t.get("files"))
    if len(files) < 2:
        raise ValueError("混剪至少需要 2 个素材")
    outdir = _out_dir(t)
    mode = str(t.get("mixMode") or t.get("mode") or "interleave")
    if mode in ("join", "sequential", "首尾相接"):
        mode = "sequential"
    else:
        mode = "interleave"
    order = str(t.get("order") or "order")
    seg_mode = str(t.get("segmentMode") or "fixed")
    pace = str(t.get("pace") or "medium")
    pace_len = {"fast": 2.0, "medium": 3.5, "slow": 5.0}.get(pace, 3.5)
    clip_len = max(0.5, float(t.get("clipLen") or pace_len))
    skip_bad = bool(t.get("skipBad", False))
    ratio = max(0.2, min(1.0, float(t.get("analyzeRatio") or 0.6)))
    fill = str(t.get("fill") or "keep")
    mute = bool(t.get("mute", False))
    transition = str(t.get("transition") or "none")
    td = float(t.get("transitionDur") or 0.6)
    crf = int(t.get("crf") or 20)
    rounds = max(1, min(10, int(t.get("rounds") or 1)))
    out = _stem(files[0], f"混剪_{mode}", outdir).with_suffix(".mp4")

    pool = list(files)
    if order == "shuffle":
        random.shuffle(pool)

    if mode == "sequential":
        on_progress("正在按首尾相接合成…", 25)
        if transition != "none":
            _xfade_concat(pool, out, transition, td, crf, mute=mute, fill=fill)
        else:
            _concat(pool, out, crf, mute=mute, fill=fill)
        return {"out": str(out), "files": [str(out)], "count": len(pool), "resultType": "single"}

    # 穿插：按轮从各素材抽取片段后交叉排列
    analyzed = []
    for idx, f in enumerate(pool):
        on_progress(f"分析镜头 {idx + 1}/{len(pool)}…", 5 + int(idx * 35 / len(pool)))
        info = _probe(f)
        d = float(info.get("duration") or 0)
        bad = _bad_spans(f, ratio) if skip_bad else []
        cuts = _scene_times(f, 0.30)[:120] if seg_mode == "shot" else []
        analyzed.append({"file": f, "dur": d, "bad": bad, "cuts": cuts})

    segs: list[tuple[Path, float, float]] = []
    for r in range(rounds):
        for a in analyzed:
            d = a["dur"]
            if d <= 0.4:
                continue
            slen = min(clip_len, d)
            limit = d * ratio if seg_mode == "shot" else d
            candidates = []
            if seg_mode == "shot" and a["cuts"]:
                bounds = [0.0] + [c for c in a["cuts"] if 0.3 < c < limit] + [min(d, limit)]
                for s, e in zip(bounds, bounds[1:]):
                    if e - s >= 0.6:
                        candidates.append((s, min(e, s + slen)))
            if not candidates:
                step = max(0.8, slen * 1.15)
                t0 = 0.0 if seg_mode == "shot" else (r * step + random.uniform(0, 0.35))
                t0 = max(0.0, min(t0, max(0.0, d - slen)))
                candidates = [(t0, min(d, t0 + slen))]
            # 跳过废片：挑选中间点不落在黑屏/定格/静音区间的片段
            good = [(s, e) for s, e in candidates if not _in_bad((s + e) / 2, a["bad"]) and e - s >= 0.4]
            if not good:
                continue
            s, e = good[(r + len(segs)) % len(good)]
            segs.append((a["file"], s, e))
    if not segs:
        raise RuntimeError("没有可用片段（可能全部被判为废片，请关闭「跳过废片」后重试）")

    work = OUT_DIR / "_tmp" / f"montage_{int(time.time() * 1000)}"
    work.mkdir(parents=True, exist_ok=True)
    try:
        parts = []
        for i, (f, s, e) in enumerate(segs):
            on_progress(f"抽取片段 {i + 1}/{len(segs)}…", 42 + int(i * 38 / len(segs)))
            mid = work / f"p{i:03d}.mp4"
            _cut_segment(f, s, e, mid, lossless=False, mute=mute)
            parts.append(mid)
        if transition != "none":
            on_progress("正在合成转场…", 84)
            _xfade_concat(parts, out, transition, td, crf, mute=mute, fill=fill)
        else:
            on_progress("正在合成成片…", 84)
            _concat(parts, out, crf, mute=mute, fill=fill)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return {"out": str(out), "files": [str(out)], "count": len(segs), "resultType": "single"}


# ---------------- 过滤（去停顿 / 去口误 / 黑帧 / 定格 / 响度） ----------------
def _pause_segments(video: Path, rms_db: float = -42.0, min_sil: float = 0.28,
                    keep_pad: float = 0.06) -> list[tuple[float, float]]:
    """20ms 窗 RMS 自适应静音检测，返回应保留的非静音区间。"""
    info = _probe(video)
    dur = info["duration"]
    if dur <= 0:
        return []
    wav = OUT_DIR / "_tmp" / f"rms_{int(time.time() * 1000)}.wav"
    wav.parent.mkdir(parents=True, exist_ok=True)
    try:
        code, _, _ = _run([str(FFMPEG), "-y", "-hide_banner", "-loglevel", "error", "-i", str(video),
                           "-vn", "-ac", "1", "-ar", "16000", str(wav)])
        if code != 0:
            return []
        import wave
        with wave.open(str(wav), "rb") as w:
            raw = w.readframes(w.getnframes())
            sr = w.getframerate()
        x = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        if x.size == 0:
            return []
        win = max(1, int(sr * 0.02))
        n = len(x) // win
        if n == 0:
            return []
        rms = np.sqrt(np.mean((x[:n * win].reshape(n, win)) ** 2, axis=1) + 1e-12)
        thr = max(10 ** (rms_db / 20), float(np.percentile(rms, 8)) * 0.75)
        silent = rms < thr
        # 合并连续静音窗，超过 min_sil 的才判定为停顿
        spans = []
        i = 0
        while i < n:
            if silent[i]:
                j = i
                while j < n and silent[j]:
                    j += 1
                if (j - i) * 0.02 >= min_sil:
                    spans.append((i * 0.02, j * 0.02))
                i = j
            else:
                i += 1
        # 由静音区间反推保留区间
        keep = []
        cur = 0.0
        for a, b in spans:
            sa = max(cur, a - keep_pad)
            if sa > cur + 0.15:
                keep.append((cur, sa))
            cur = min(dur, b + keep_pad)
        if cur < dur - 0.15:
            keep.append((cur, dur))
        return keep or [(0.0, dur)]
    finally:
        try:
            wav.unlink()
        except Exception:
            pass


def _do_filter(t: dict, on_progress):
    files = _norm_files(t.get("files"))
    if not files:
        raise ValueError("请先选择视频文件")
    src = files[0]
    mode = t.get("mode") or "denoise_pause"
    out = _stem(src, f"过滤_{mode}").with_suffix(".mp4")

    if mode == "denoise_pause":
        level = t.get("level") or "balanced"
        cfg = {"gentle": (-38.0, 0.55, 0.10), "balanced": (-42.0, 0.28, 0.06),
               "tight": (-45.0, 0.15, 0.03)}.get(level, (-42.0, 0.28, 0.06))
        keep = _pause_segments(src, cfg[0], cfg[1], cfg[2])
        on_progress(f"检测到 {len(keep)} 段有效语音，正在重接…", 50)
        if len(keep) <= 1:
            shutil.copyfile(src, out)
            return {"out": str(out), "files": [str(out)], "kept": 1, "removed": 0, "resultType": "single"}
        work = OUT_DIR / "_tmp" / f"flt_{int(time.time() * 1000)}"
        work.mkdir(parents=True, exist_ok=True)
        try:
            parts = []
            for i, (s, e) in enumerate(keep):
                mid = work / f"k{i:03d}.mp4"
                _cut_segment(src, s, e, mid, lossless=False)
                parts.append(mid)
            _concat(parts, out)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        return {"out": str(out), "files": [str(out)], "kept": len(keep), "removed": len(keep) - 1, "resultType": "single"}

    if mode == "loudnorm":
        code, _, err = _run([str(FFMPEG), "-hide_banner", "-nostats", "-i", str(src),
                             "-af", "ebur128=peak=true", "-f", "null", "-"])
        m = re.search(r"I:\s*(-?[0-9.]+) LUFS", err)
        in_lufs = float(m.group(1)) if m else -18.0
        target = float(t.get("targetLufs") or -14.0)
        code, _, err = _run([str(FFMPEG), "-y", "-hide_banner", "-loglevel", "error", "-i", str(src),
                             "-af", f"loudnorm=I={target}:TP=-1.5:LRA=11:measured_I={in_lufs}",
                             "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", str(out)])
        if code != 0:
            raise RuntimeError(f"响度归一化失败：{(err or '')[-300:]}")
        return {"out": str(out), "files": [str(out)], "inputLufs": in_lufs, "targetLufs": target, "resultType": "single"}

    if mode in ("black", "freeze"):
        vf = "blackdetect=d=0.2:pix_th=0.10" if mode == "black" else "freezedetect=n=-60dB:d=0.5"
        code, _, err = _run([str(FFMPEG), "-hide_banner", "-nostats", "-i", str(src), "-vf", vf, "-f", "null", "-"])
        key = "black_" if mode == "black" else "freeze_"
        ranges = []
        cur = None
        for line in err.splitlines():
            if f"{key}start:" in line:
                m = re.search(r"([0-9.]+)", line.split(f"{key}start:")[-1])
                cur = float(m.group(1)) if m else None
            elif f"{key}end:" in line and cur is not None:
                m = re.search(r"([0-9.]+)", line.split(f"{key}end:")[-1])
                if m:
                    ranges.append({"start": cur, "end": float(m.group(1))})
                cur = None
        rep = _stem(src, f"检测_{mode}").with_suffix(".json")
        rep.write_text(json.dumps({"file": str(src), "mode": mode, "ranges": ranges}, ensure_ascii=False, indent=1), encoding="utf-8")
        return {"out": str(rep), "files": [str(rep)], "ranges": ranges, "resultType": "report"}

    # shots：镜头列表
    pts = _scene_times(src, float(t.get("threshold") or 0.30))
    rep = _stem(src, "镜头列表").with_suffix(".json")
    rep.write_text(json.dumps({"file": str(src), "points": pts, "count": len(pts) + 1}, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"out": str(rep), "files": [str(rep)], "points": pts, "resultType": "report"}


# ---------------- 字幕（本地提取，不含翻译） ----------------
def _do_subtitle(t: dict, on_progress):
    from backend import subtitle as sub
    files = _norm_files(t.get("files"))
    if not files:
        raise ValueError("请先选择视频或音频文件")
    engine = str(t.get("engine") or "funasr")
    model = "funasr" if engine == "funasr" else str(t.get("model") or "base")
    fmt = str(t.get("format") or "all")
    font_size = max(0, min(120, int(t.get("fontSize") or 0)))

    def _prog(msg: str, pct: int):
        on_progress(msg, max(5, min(95, int(pct))))

    segs, used = sub.extract_segments(files[0], model=model, on_progress=_prog, prefer="auto")
    if not segs:
        raise RuntimeError(f"未识别到口播或字幕内容（{used or '音轨解码失败'}），请确认文件含有效音轨或画面字幕；若为长视频可稍后重试")
    on_progress("写出字幕文件…", 96)
    base = _stem(files[0], "本地提取")
    produced: list[str] = []
    targets = ["srt", "ass", "txt"] if fmt == "all" else [fmt]
    for kind in targets:
        p = base.with_suffix("." + kind)
        if kind == "srt":
            text = sub.segments_to_srt(segs)
        elif kind == "ass":
            text = sub.segments_to_ass(segs, font_size)
        else:
            text = sub.segments_to_text(segs)
        p.write_text(text, encoding="utf-8")
        produced.append(str(p))
    return {"out": produced[0], "files": produced, "count": len(segs),
            "step": f"已完成 · {used} · {len(segs)} 段", "resultType": "single"}


# ---------------- 转换（视频 / PDF / 图片） ----------------
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".ico", ".tif", ".tiff"}


def _convert_pdf(files: list[Path], t: dict, on_progress) -> dict:
    try:
        from pypdf import PdfReader, PdfWriter
    except ImportError:
        raise RuntimeError("未安装本地 PDF 组件（pypdf），请补齐 runtime\\py 依赖")

    def _pages(p: Path) -> int:
        return len(PdfReader(str(p)).pages)

    action = t.get("pdfAction") or "to_images"
    if action == "merge":
        if len(files) < 2:
            raise ValueError("合并 PDF 至少需要两个文件")
        writer = PdfWriter()
        for p in files:
            for page in PdfReader(str(p)).pages:
                writer.add_page(page)
        out = _stem(files[0], "PDF合并").with_suffix(".pdf")
        with out.open("wb") as f:
            writer.write(f)
        return {"out": str(out), "files": [str(out)], "count": 1, "resultType": "single"}

    if action == "split":
        outs: list[str] = []
        total = max(1, sum(_pages(p) for p in files))
        for p in files:
            reader = PdfReader(str(p))
            for n, page in enumerate(reader.pages):
                writer = PdfWriter()
                writer.add_page(page)
                op = _stem(p, f"第{n + 1}页").with_suffix(".pdf")
                with op.open("wb") as f:
                    writer.write(f)
                outs.append(str(op))
                on_progress(f"拆页 {len(outs)}/{total}…", 10 + int(len(outs) * 85 / total))
        return {"out": outs[0], "files": outs, "count": len(outs), "resultType": "multi"}

    # to_images：PDF 转 JPG / PNG，逐页输出
    try:
        import pypdfium2 as pdfium
    except ImportError:
        raise RuntimeError("未安装本地 PDF 渲染组件（pypdfium2），请补齐 runtime\\py 依赖")
    fmt = "png" if str(t.get("pdfImageFormat") or "jpg").lower() in ("png", ".png") else "jpg"
    dpi = max(48, min(300, int(t.get("dpi") or 120)))
    quality = max(30, min(100, int(t.get("quality") or 90)))
    outs = []
    total = max(1, sum(_pages(p) for p in files))
    for p in files:
        doc = pdfium.PdfDocument(str(p))
        for n in range(len(doc)):
            im = doc[n].render(scale=dpi / 72.0).to_pil().convert("RGB")
            out = _stem(p, f"第{n + 1}页").with_suffix(".png" if fmt == "png" else ".jpg")
            if fmt == "png":
                im.save(str(out), format="PNG", optimize=True)
            else:
                im.save(str(out), format="JPEG", quality=quality, optimize=True)
            outs.append(str(out))
            on_progress(f"转图片 {len(outs)}/{total}…", 10 + int(len(outs) * 85 / total))
        doc.close()
    return {"out": outs[0], "files": outs, "count": len(outs), "resultType": "multi"}


def _convert_image(files: list[Path], t: dict, on_progress) -> dict:
    from PIL import Image
    action = t.get("imgAction") or "format"
    fmt = str(t.get("imgFormat") or "png").lower().lstrip(".")
    if fmt == "jpeg":
        fmt = "jpg"
    if fmt not in ("jpg", "png", "ico", "pdf", "webp", "bmp"):
        raise ValueError("不支持的图片目标格式")
    quality = max(20, min(100, int(t.get("quality") or 85)))
    target_kb = max(5, min(20000, int(t.get("targetKB") or 80)))
    outs: list[str] = []
    for i, p in enumerate(files):
        on_progress(f"处理图片 {i + 1}/{len(files)}…", 10 + int(i * 85 / len(files)))
        with Image.open(p) as raw:
            im = raw.convert("RGB")
            out = _stem(p, "压缩" if action == "compress" else f"转{fmt.upper()}").with_suffix("." + fmt)
            if fmt == "pdf":
                im.save(str(out), format="PDF", resolution=96.0)
            elif fmt == "ico":
                im.save(str(out), format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
            elif action == "compress":
                best: tuple[int, bytes] | None = None
                if fmt == "png":
                    for colors in (256, 128, 64, 32):
                        import io as _io
                        buf = _io.BytesIO()
                        method = getattr(getattr(Image, "Quantize", Image), "FASTOCTREE", getattr(Image, "FASTOCTREE", 2))
                        im.quantize(colors=colors, method=method).save(buf, format="PNG", optimize=True)
                        data = buf.getvalue()
                        if best is None or len(data) < best[0]:
                            best = (len(data), data)
                        if len(data) <= target_kb * 1024:
                            break
                else:
                    for q in (90, 80, 70, 60, 50, 40, 30, 20):
                        import io as _io
                        buf = _io.BytesIO()
                        im.save(buf, format="JPEG", quality=q, optimize=True, progressive=True)
                        data = buf.getvalue()
                        if best is None or len(data) < best[0]:
                            best = (len(data), data)
                        if len(data) <= target_kb * 1024:
                            break
                out.write_bytes(best[1])
            elif fmt == "jpg":
                im.save(str(out), format="JPEG", quality=quality, optimize=True)
            else:
                im.save(str(out), format=fmt.upper())
            outs.append(str(out))
    return {"out": outs[0], "files": outs, "count": len(outs), "resultType": "multi" if len(outs) > 1 else "single"}


def _do_convert(t: dict, on_progress):
    files = _norm_files(t.get("files"))
    if not files:
        raise ValueError("请先选择要转换的文件")
    first = files[0].suffix.lower()
    if first == ".pdf" or any(p.suffix.lower() == ".pdf" for p in files):
        return _convert_pdf([p for p in files if p.suffix.lower() == ".pdf"], t, on_progress)
    if first in IMAGE_EXTS:
        return _convert_image([p for p in files if p.suffix.lower() in IMAGE_EXTS], t, on_progress)

    src = files[0]
    fmt = (t.get("format") or "mp4").lower().lstrip(".")
    aspect = t.get("aspect") or "keep"
    crf = 20
    preset = "veryfast"
    out = _stem(src, f"转换_{fmt}").with_suffix("." + fmt)
    vf_parts = []
    if aspect == "9:16":
        vf_parts.append("scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=black")
    elif aspect == "16:9":
        vf_parts.append("scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2:color=black")
    elif aspect == "1:1":
        vf_parts.append("scale=1080:1080:force_original_aspect_ratio=decrease,pad=1080:1080:(ow-iw)/2:(oh-ih)/2:color=black")
    elif aspect == "9:16_blur":
        vf_parts.append("split[bg][fg];[bg]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=20:2[b];[fg]scale=1080:1920:force_original_aspect_ratio=decrease[f];[b][f]overlay=(W-w)/2:(H-h)/2")
    cmd = [str(FFMPEG), "-y", "-hide_banner", "-loglevel", "error", "-i", str(src)]
    if vf_parts:
        cmd += ["-filter_complex" if "split[" in vf_parts[0] else "-vf", vf_parts[0]]
    if fmt in ("mp4", "mov", "mkv"):
        cmd += ["-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart"]
    elif fmt == "webm":
        cmd += ["-c:v", "libvpx-vp9", "-crf", str(crf), "-b:v", "0", "-c:a", "libopus"]
    elif fmt in ("mp3", "m4a", "wav"):
        cmd += ["-vn", "-c:a", "libmp3lame" if fmt == "mp3" else ("aac" if fmt == "m4a" else "pcm_s16le")]
    cmd += [str(out)]
    dur = _probe(src)["duration"]
    on_progress("转码中…", 3)
    code, _, err = _run_progress(cmd, dur, on_progress)
    if code != 0 or not out.is_file():
        raise RuntimeError(f"转换失败：{(err or '')[-300:]}")
    on_progress("转码完成", 98)
    return {"out": str(out), "files": [str(out)], "resultType": "single"}


# ---------------- 音频（降噪 / 提取音轨） ----------------
AUDIO_CODECS = {
    "mp3": ["-c:a", "libmp3lame", "-b:a", "192k"],
    "wav": ["-c:a", "pcm_s16le"],
    "m4a": ["-c:a", "aac", "-b:a", "192k"],
    "aac": ["-c:a", "aac", "-b:a", "192k"],
    "flac": ["-c:a", "flac"],
    "ogg": ["-c:a", "libvorbis", "-q:a", "4"],
}


def _denoise_filter(level: str = "standard") -> str:
    """真实生效的多级降噪链：高通去低频轰鸣 + FFT 谱减 + 语音动态归一化。"""
    # 参数组合参考 GitHub PikkuJanne/WinAudioClean 实测链路：
    # afftdn 的 nf 需匹配常见底噪电平（-25dB 左右），配合 agate 噪声门才能有效抑制；
    # 后级 dynaudnorm 只做响度均衡，不单独用于降噪。
    cfg = {
        "gentle": "highpass=f=60,afftdn=nf=-35:nr=6,agate=range=0.15:threshold=0.004",
        "standard": "adeclip,highpass=f=80,adeclick,afftdn=nf=-25,agate=range=0.056:threshold=0.0056,dynaudnorm=f=200:g=11:p=0.85:m=20:s=12",
        "strong": "adeclip,highpass=f=100,adeclick,afftdn=nf=-25:nr=20,agate=range=0.02:threshold=0.008,dynaudnorm=f=200:g=11:p=0.85:m=20:s=12,lowpass=f=9000",
    }
    return cfg.get(level, cfg["standard"])


def _do_miyin(t: dict, on_progress):
    files = _norm_files(t.get("files"))
    if not files:
        raise ValueError("请先选择视频或音频文件")
    src = files[0]
    mode = t.get("mode") or "denoise"
    fmt = str(t.get("format") or "mp3").lower().lstrip(".")
    if fmt not in AUDIO_CODECS:
        fmt = "mp3"
    level = str(t.get("level") or "standard")
    af = _denoise_filter(level)
    outdir = _out_dir(t)

    if mode == "normalize":
        """音量统一：把每个素材统一到 -14 LUFS / -1.5 dBTP，解决忽大忽小。"""
        made = []
        for i, src in enumerate(files):
            out = _stem(src, "音量统一", outdir).with_suffix("." + fmt)
            cmd = [str(FFMPEG), "-y", "-hide_banner", "-loglevel", "error", "-i", str(src), "-vn",
                   "-af", "loudnorm=I=-14:TP=-1.5:LRA=11:linear=true", "-ar", "48000"]
            cmd += AUDIO_CODECS[fmt] + [str(out)]
            on_progress(f"音量统一 {i + 1}/{len(files)}…", 10 + int(i * 80 / len(files)))
            code, _, err = _run(cmd)
            if code != 0:
                raise RuntimeError(f"音量统一失败：{src.name} {(err or '')[-300:]}")
            made.append(out)
        return {"out": str(made[0]), "files": [str(x) for x in made],
                "count": len(made), "resultType": "multi"}

    if mode in ("separate_vocal", "separate_music", "separate_both"):
        """本地无模型人声/配乐分离：双声道中心声道抵消 + 语音频段均衡。

        人声位于中心声道，配乐多为左右声道展开；用 mid/side 变换与带通
        做快速近似分离，输出 WAV，全程本机 FFmpeg，无需下载 64MB 模型。
        """
        made = []
        for i, src in enumerate(files[:1]):
            info = _probe(src)
            stereo = (info.get("channels") or 2) >= 2
            vocal_af = ("pan=mono|c0=0.5*c0+0.5*c1,highpass=f=110,lowpass=f=4200,"
                        "afftdn=nf=-25,agate=range=0.08:threshold=0.004,dynaudnorm=f=200:g=9"
                        if stereo else "highpass=f=110,lowpass=f=4200,afftdn=nf=-25,dynaudnorm=f=200:g=9")
            music_af = ("pan=stereo|c0=0.5*c0-0.5*c1|c1=0.5*c1-0.5*c0,highpass=f=60,lowpass=f=12000"
                        if stereo else "highpass=f=60,lowpass=f=260")
            tasks = []
            if mode in ("separate_vocal", "separate_both"):
                tasks.append(("只要人声", vocal_af, "wav"))
            if mode in ("separate_music", "separate_both"):
                tasks.append(("只要配乐", music_af, "wav"))
            for j, (tag, filt, ext) in enumerate(tasks):
                out = _stem(src, f"人声分离_{tag}", outdir).with_suffix("." + ext)
                cmd = [str(FFMPEG), "-y", "-hide_banner", "-loglevel", "error", "-i", str(src), "-vn",
                       "-af", filt, "-acodec", "pcm_s16le", str(out)]
                on_progress(f"正在分离：{tag}…", 15 + int(j * 70 / len(tasks)))
                code, _, err = _run_progress(cmd, info["duration"], on_progress, 15, 88)
                if code != 0:
                    raise RuntimeError(f"人声分离失败：{(err or '')[-300:]}")
                made.append(out)
        return {"out": str(made[0]), "files": [str(x) for x in made],
                "count": len(made), "resultType": "multi"}

    if mode == "denoise_video":
        out = _stem(src, "音频_降噪成片", outdir).with_suffix(".mp4")
        cmd = [str(FFMPEG), "-y", "-hide_banner", "-loglevel", "error", "-i", str(src),
               "-af", af, "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", str(out)]
        on_progress("正在降噪并保留画面…", 30)
        code, _, err = _run(cmd)
        if code != 0:
            raise RuntimeError(f"降噪失败：{(err or '')[-300:]}")
        return {"out": str(out), "files": [str(out)], "resultType": "single"}

    tag = "降噪" if mode == "denoise" else "提取音轨"
    out = _stem(src, f"音频_{tag}", outdir).with_suffix("." + fmt)
    cmd = [str(FFMPEG), "-y", "-hide_banner", "-loglevel", "error", "-i", str(src), "-vn"]
    if mode == "denoise":
        cmd += ["-af", af]
    cmd += AUDIO_CODECS[fmt] + [str(out)]
    dur = _probe(src)["duration"]
    on_progress("正在处理音频…", 3)
    code, _, err = _run_progress(cmd, dur, on_progress)
    if code != 0:
        raise RuntimeError(f"音频处理失败：{(err or '')[-300:]}")
    on_progress("音频处理完成", 98)
    return {"out": str(out), "files": [str(out)], "format": fmt, "resultType": "single"}


# ---------------- 审片（合规词表 + 音画质检） ----------------
RISK_WORDS = {
    "极限用语": ["最好", "第一", "唯一", "顶级", "最强", "绝对", "国家级", "最", "全网最低",
                 "best", "number one", "No.1", "top quality", "guaranteed", "absolute"],
    "收益承诺": ["稳赚", "包赚", "月入过万", "零风险", "保本", "躺赚", "稳赢", "必赚", "日入", "轻松赚钱",
                 "earn money", "get rich", "risk-free", "make money fast"],
    "引流词": ["加微信", "加v", "加V", "私信", "微信号", "扫码加", "联系微信", "进群",
               "WeChat", "DM us", "contact us", "add me"],
    "诱导互动": ["扣1", "打1", "扣666", "点关注不迷路", "评论区扣", "comment 1"],
    "医疗功效": ["治病", "疗效", "包治", "降血压", "抗癌", "养生功效", "cure", "medical effect"],
}


def _risk_hits(texts: list[str]) -> list[dict]:
    hits = []
    for txt in texts:
        for cat, words in RISK_WORDS.items():
            for w in words:
                hay = txt if ord(w[0]) > 127 else txt.lower()
                needle = w if ord(w[0]) > 127 else w.lower()
                if needle in hay:
                    hits.append({"category": cat, "word": w, "text": txt[:120]})
    return hits


def _do_review(t: dict, on_progress):
    """批量审片：逐条排队检查声音与画面、竖横屏、合规词，输出「可以发 / 要你看」。"""
    from backend import subtitle as sub
    files = _norm_files(t.get("files"))
    if not files:
        raise ValueError("请先选择视频文件")
    outdir = _out_dir(t)
    deep_asr = bool(t.get("scanAsr", False))
    items: list[dict] = []
    for i, src in enumerate(files):
        on_progress(f"在查声音和画面… ({i + 1}/{len(files)}) {src.name}", 6 + int(i * 84 / len(files)))
        info = _probe(src)
        code, _, err = _run([str(FFMPEG), "-hide_banner", "-nostats", "-i", str(src),
                             "-filter_complex", "ebur128=peak=true,blackdetect=d=0.5:pix_th=0.10,"
                                                "freezedetect=n=-60dB:d=1.0,silencedetect=noise=-42dB:d=0.8",
                             "-f", "null", "-"])
        lufs_m = re.search(r"I:\s*(-?[0-9.]+) LUFS", err)
        lufs = float(lufs_m.group(1)) if lufs_m else None
        blacks = [[float(a), float(b)] for a, b in re.findall(r"black_start:([0-9.]+).*?black_end:([0-9.]+)", err)]
        freezes = [[float(a), float(b)] for a, b in re.findall(r"freeze_start:([0-9.]+).*?freeze_end:([0-9.]+)", err)]
        sils = re.findall(r"silence_end:\s*([0-9.]+)\s*\|\s*silence_duration:\s*([0-9.]+)", err)

        texts: list[str] = []
        try:
            texts = [str(c.get("text") or "") for c in sub.soft_subtitles(src, OUT_DIR / "_tmp" / "revsub")]
        except Exception:
            pass
        if deep_asr and not texts and info.get("has_audio"):
            try:
                wav = OUT_DIR / "_tmp" / f"rev_{int(time.time() * 1000)}.wav"
                wav.parent.mkdir(parents=True, exist_ok=True)
                c2, _, _ = _run([str(FFMPEG), "-y", "-hide_banner", "-loglevel", "error", "-i", str(src),
                                 "-vn", "-ac", "1", "-ar", "16000", str(wav)])
                if c2 == 0:
                    texts = [str(s.get("text") or "") for s in sub.funasr_segments(wav, "funasr")]
                try:
                    wav.unlink()
                except Exception:
                    pass
            except Exception:
                pass
        hits = _risk_hits([x for x in texts if x.strip()])
        reasons = []
        if hits:
            reasons.append(f"合规词 {len(hits)} 处：{'、'.join(sorted({h['word'] for h in hits})[:4])}")
        if blacks:
            reasons.append(f"黑屏 {len(blacks)} 段")
        if freezes:
            reasons.append(f"定格 {len(freezes)} 段")
        if lufs is not None and (lufs < -20 or lufs > -9):
            reasons.append(f"响度 {lufs:.1f} LUFS 偏离 -14")
        if sils and info["duration"] > 0:
            sil_ratio = sum(float(d) for _, d in sils) / info["duration"]
            if sil_ratio > 0.35:
                reasons.append(f"静音占比 {int(sil_ratio * 100)}%")
        verdict = "要你看" if reasons else "可以发"
        items.append({
            "id": f"r{i}", "name": src.name, "path": str(src),
            "status": "done", "orientation": "竖屏" if info["height"] > info["width"] else "横屏",
            "duration": round(info["duration"], 2), "width": info["width"], "height": info["height"],
            "lufs": lufs, "blackSpans": blacks, "freezeSpans": freezes,
            "verdict": verdict, "reasons": reasons, "hits": hits[:20],
        })

    stamp = time.strftime("%Y%m%d%H%M%S")
    out = outdir / f"审片报告_{stamp}.json"
    md = outdir / f"审片报告_{stamp}.md"
    report = {"at": int(time.time() * 1000), "count": len(items),
              "attention": sum(1 for x in items if x["verdict"] == "要你看"), "items": items}
    lines = [f"# 批量审片报告（{len(items)} 条，{report['attention']} 处要你看）", ""]
    for x in items:
        lines.append(f"- **{x['name']}** · {x['orientation']} · {x['duration']:.1f}s · "
                     f"{x['verdict']}" + (f"（{'；'.join(x['reasons'])}）" if x["reasons"] else ""))
    md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"out": str(md), "files": [str(md), str(out)], "report": report,
            "items": items, "resultType": "report"}


_DISPATCH = {
    "montage": _do_montage, "filter": _do_filter,
    "subtitle": _do_subtitle, "convert": _do_convert,
    "miyin": _do_miyin, "review": _do_review,
}


def fj_start(module: str, payload: dict | None = None) -> dict:
    if module not in _DISPATCH:
        raise ValueError(f"未知功能模块：{module}")
    t = {
        "id": f"f{int(time.time() * 1000)}_{threading.get_ident() % 1000}",
        "module": module, "name": next((m["name"] for m in MODULES if m["id"] == module), module),
        "params": payload or {}, "status": "running", "step": "准备中…", "percent": 2,
        "out": "", "files": [], "resultType": "", "error": "", "created": int(time.time() * 1000),
    }
    with _LOCK:
        _TASKS.insert(0, t)
    _save()
    threading.Thread(target=_worker, args=(t,), daemon=True).start()
    return dict(t)


def _worker(t: dict):
    _last = [0.0, -1]
    def on_progress(step: str, pct: int):
        pct = max(2, min(99, int(pct)))
        now = time.time()
        if now - _last[0] < 0.5 and pct == _last[1]:
            return
        _last[0], _last[1] = now, pct
        _set(t, step=step, percent=pct)
    try:
        res = _DISPATCH[t["module"]](t["params"] or {}, on_progress)
        _set(t, status="completed", percent=100, step=res.get("step") or "已完成", error="",
             out=res.get("out", ""), files=res.get("files", []),
             resultType=res.get("resultType", "single"))
        for k in ("count", "kept", "removed", "plan", "offsets", "report", "points", "ranges", "cues", "items"):
            if k in res:
                _set(t, **{k: res[k]})
    except Exception as e:
        _set(t, status="failed", step="失败", error=str(e)[-600:])
