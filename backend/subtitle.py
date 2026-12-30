"""本地字幕/口播提取：内嵌字幕轨 → 本地语音识别（FunASR / Whisper） → 画面 OCR 兜底。

与「非丨剪」等本地字幕工具一致，主链路直接对音轨做语音识别，不依赖固定字幕位置；
仅当视频无音轨或语音识别为空时才回退到画面 OCR。全部本机完成。
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import numpy as np

from backend import guanliu as g

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_OCR = None


def _run(cmd: list[str], timeout: int = 600) -> tuple[int, str, str]:
    from backend import procs
    return procs.run(cmd, timeout=timeout)


def _ocr():
    global _OCR
    if _OCR is None:
        from rapidocr_onnxruntime import RapidOCR
        _OCR = RapidOCR()
    return _OCR


def _srt_time(sec: float) -> str:
    ms = max(0, int(round(sec * 1000)))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def parse_srt(text: str) -> list[dict]:
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    out = []
    for b in re.split(r"\n\s*\n", text):
        lines = [x.strip() for x in b.split("\n") if x.strip()]
        idx = next((i for i, l in enumerate(lines) if "-->" in l), -1)
        if idx < 0:
            continue
        m = re.search(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)", lines[idx])
        if not m:
            continue
        v = [int(x) for x in m.groups()]
        start = v[0] * 3600 + v[1] * 60 + v[2] + v[3] / 1000
        end = v[4] * 3600 + v[5] * 60 + v[6] + v[7] / 1000
        txt = " ".join(lines[idx + 1:]).strip()
        if txt:
            out.append({"start": start, "end": end, "text": txt, "source": "subtitle"})
    return out


def soft_subtitles(src: Path, work: Path) -> list[dict]:
    ffprobe = g.RUNTIME / "ffprobe.exe"
    if not ffprobe.is_file():
        return []
    code, out, _ = _run([str(ffprobe), "-v", "error", "-select_streams", "s",
                         "-show_entries", "stream=index", "-of", "json", str(src)], timeout=60)
    if code != 0:
        return []
    try:
        streams = json.loads(out or "{}").get("streams") or []
    except Exception:
        return []
    if not streams:
        return []
    srt = work / "soft.srt"
    code, _, _ = _run([str(g.RUNTIME / "ffmpeg.exe"), "-y", "-hide_banner", "-loglevel", "error",
                       "-i", str(src), "-map", "0:s:0", str(srt)], timeout=600)
    if code == 0 and srt.is_file():
        return parse_srt(srt.read_text(encoding="utf-8-sig", errors="ignore"))
    return []


def burned_subtitles(src: Path, duration: float, on_progress=None) -> list[dict]:
    import cv2
    ff = str(g.RUNTIME / "ffmpeg.exe")
    step = 0.8
    total = min(600, int(duration / step) + 1) if duration > 0 else 0
    from backend import ocr_subtitle
    ocr = _ocr()
    raw: list[tuple[float, str]] = []
    for i in range(total):
        t = round(i * step, 2)
        if on_progress and i % 20 == 0:
            on_progress("识别画面字幕…", 15 + int(i * 35 / max(1, total)))
        from backend import procs
        code, raw_out, _ = procs.run([ff, "-hide_banner", "-loglevel", "error", "-ss", str(t), "-i", str(src),
                                      "-frames:v", "1", "-vf", "scale=960:-2", "-f", "image2pipe",
                                      "-vcodec", "mjpeg", "-"], timeout=40, text=False)
        if code != 0 or not raw_out:
            continue
        im = cv2.imdecode(np.frombuffer(raw_out, dtype=np.uint8), cv2.IMREAD_COLOR)
        if im is None:
            continue
        lines = ocr_subtitle.subtitle_lines(ocr, im)
        if lines:
            raw.append((t, "\n".join(lines)))
    return ocr_subtitle.merge_frames(raw, step)


def whisper_segments(wav: Path, model: str, on_progress=None) -> list[dict]:
    import os
    if not os.environ.get("HF_ENDPOINT"):
        os.environ["HF_ENDPOINT"] = "https://hf-mirror.com"
    from faster_whisper import WhisperModel
    if on_progress:
        on_progress("加载本地语音模型…", 10)
    engine = WhisperModel(model, device="cpu", compute_type="int8",
                          download_root=str(g.RUNTIME / "whisper"))
    segs, _ = engine.transcribe(str(wav), beam_size=5, vad_filter=True)
    out = []
    for s in segs:
        txt = (s.text or "").strip()
        if txt:
            out.append({"start": float(s.start or 0), "end": float(s.end or 0),
                        "text": txt, "source": "asr"})
    return out


def funasr_segments(wav: Path, model: str = "funasr", on_progress=None) -> list[dict]:
    """FunASR ONNX / Paraformer + FSMN VAD + CT-Transformer 标点恢复（CPU 本地）。"""
    from backend import funasr_asr
    return funasr_asr.transcribe(wav, model, on_progress)


def _to_simplified(text: str) -> str:
    try:
        from zhconv import convert
        return convert(text, "zh-cn")
    except Exception:
        return text


def segments_to_text(segs: list[dict]) -> str:
    if not segs:
        return ""
    # OCR 逐帧去重后往往已带换行；ASR/字幕按句输出
    return "\n".join(_to_simplified(str(s["text"]).strip()) for s in segs if str(s["text"]).strip())


def segments_to_srt(segs: list[dict]) -> str:
    blocks = []
    for i, s in enumerate(segs, 1):
        txt = _to_simplified(str(s.get("text") or "").strip())
        if not txt:
            continue
        blocks.append(f"{i}\n{_srt_time(float(s.get('start') or 0))} --> {_srt_time(float(s.get('end') or 0))}\n{txt}")
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def segments_to_ass(segs: list[dict], font_size: int = 0, margin_v: int = 48) -> str:
    """生成可直接烧录的中文字幕 ASS（无翻译，仅本地提取结果）。"""
    fs = font_size if font_size > 0 else 44
    head = (
        "[Script Info]\nScriptType: v4.00+\nWrapStyle: 0\nScaledBorderAndShadow: yes\n"
        "PlayResX: 1080\nPlayResY: 1920\n\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, "
        "Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,Microsoft YaHei,{fs},&H00FFFFFF,&H000000FF,&H00101010,&H80000000,"
        f"0,0,0,0,100,100,0,0,1,2,1,2,40,40,{margin_v},1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    lines = []
    for s in segs:
        txt = _to_simplified(str(s.get("text") or "").strip()).replace("\n", "\\N").replace("{", "(").replace("}", ")")
        if not txt:
            continue
        lines.append(f"Dialogue: 0,{_srt_time(float(s.get('start') or 0)).replace(',', '.')},"
                     f"{_srt_time(float(s.get('end') or 0)).replace(',', '.')},Default,,0,0,0,,{txt}")
    return head + "\n".join(lines) + "\n"


def probe_duration(path: Path) -> float:
    ffprobe = g.RUNTIME / "ffprobe.exe"
    try:
        from backend import procs
        code, out, _ = procs.run([str(ffprobe), "-v", "error", "-show_entries", "format=duration",
                                  "-of", "default=nw=1:nk=1", str(path)], timeout=30)
        return float((out or "0").strip() or 0)
    except Exception:
        return 0.0


def extract_segments(src: Path, model: str = "funasr", on_progress=None,
                     prefer: str = "auto") -> tuple[list[dict], str]:
    """返回 (带时间轴的分段列表, 来源标识)。

    主链路：内嵌软字幕 → FunASR 本地语音识别 → 画面 OCR（仅无音轨兜底）。
    """
    work = src.parent / (src.stem + "_subtmp")
    work.mkdir(parents=True, exist_ok=True)
    try:
        segs: list[dict] = []
        used = ""
        if prefer in ("auto", "subtitle"):
            segs = soft_subtitles(src, work)
            if segs:
                used = "内嵌字幕"
        if not segs and prefer in ("auto", "asr"):
            wav = work / "audio.wav"
            on_progress and on_progress("提取音轨…", 8)
            code, _, err = _run([str(g.RUNTIME / "ffmpeg.exe"), "-y", "-hide_banner", "-loglevel", "error",
                                 "-i", str(src), "-vn", "-ac", "1", "-ar", "16000", str(wav)], timeout=1800)
            # 命中宿主阻断哨兵时立即抛出，让服务端重启常驻内核并重放请求
            if "SY_HOST_BLOCKED" in str(err):
                raise RuntimeError(str(err))
            if code != 0 or not wav.is_file() or wav.stat().st_size < 1024:
                # 长视频整段解码失败时改用分段 16k 单声道解码（每段 10 分钟），
                # 规避受限宿主对单次长时间 ffmpeg 进程的阻断与内存峰值。
                from backend import funasr_asr
                dur = probe_duration(src)
                step = 600
                total = max(1, int((dur + step - 1) // step)) if dur > 0 else 1
                chunks: list[Path] = []
                for i in range(total):
                    cw = work / f"audio_{i:03d}.wav"
                    c, _, e = _run([str(g.RUNTIME / "ffmpeg.exe"), "-y", "-hide_banner", "-loglevel", "error",
                                    "-ss", str(i * step), "-t", str(step), "-i", str(src),
                                    "-vn", "-ac", "1", "-ar", "16000", str(cw)], timeout=600)
                    if "SY_HOST_BLOCKED" in str(e):
                        raise RuntimeError(str(e))
                    if c == 0 and cw.is_file() and cw.stat().st_size > 1024:
                        chunks.append(cw)
                    else:
                        on_progress and on_progress(f"音轨解码受限（第 {i + 1}/{total} 段）…", 12)
                if chunks:
                    segs = []
                    for ci, cw in enumerate(chunks):
                        on_progress and on_progress(f"FunASR 转写（{ci + 1}/{len(chunks)}）…", 12 + int(ci * 70 / len(chunks)))
                        segs.extend(funasr_segments(cw, "funasr", None))
                    used = "FunASR 本地转写（分段解码）"
            else:
                segs = funasr_segments(wav, "funasr", on_progress)
                used = "FunASR 本地转写（Paraformer + VAD + 标点恢复）"
        if not segs and prefer in ("auto", "ocr"):
            dur = probe_duration(src)
            segs = burned_subtitles(src, dur, on_progress)
            if segs:
                used = "画面字幕 OCR（无音轨兜底）"
        return segs, used
    finally:
        import shutil
        shutil.rmtree(work, ignore_errors=True)


def extract_text(src: Path, model: str = "funasr", on_progress=None,
                 prefer: str = "auto", keep_vtt: bool = False) -> tuple[str, str]:
    """返回 (文本, 来源标识)。"""
    segs, used = extract_segments(src, model, on_progress, prefer)
    return segments_to_text(segs), used
