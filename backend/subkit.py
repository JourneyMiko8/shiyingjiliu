"""拾影·集流 —— 字幕核对 / 纠错 / 双语 ASS / 硬字幕成片内核。

借鉴 VideoSubtitleKit（whisper.cpp → Agent 纠错/逐句翻译 → cues.json → ASS → ffmpeg 烧录）
的工作流，用本机已具备的 faster-whisper / Argos / libass 独立实现，不复制上游脚本。

核心数据单元为 cue：{"start":float,"end":float,"text":str,"translated":str,"source":str}
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
FFMPEG = ROOT / "runtime" / "ffmpeg.exe"
FFPROBE = ROOT / "runtime" / "ffprobe.exe"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
GLOSSARY_FILE = DATA / "vtranslate" / "glossary.json"

# 品牌 / 行业术语表默认留空，由用户自行添加（错词=对词，每行一条）
DEFAULT_GLOSSARY: dict[str, str] = {}

# 常见 Whisper 中文误识别（非品牌）
DEFAULT_FIXES: dict[str, str] = {
    "嗯。": "", "啊。": "", "那个，": "", "就是，": "",
    "，。": "。", "。。": "。", "，，": "，",
}


def load_glossary() -> dict[str, str]:
    g = dict(DEFAULT_GLOSSARY)
    try:
        if GLOSSARY_FILE.is_file():
            d = json.loads(GLOSSARY_FILE.read_text(encoding="utf-8-sig"))
            if isinstance(d, dict):
                g.update({str(k): str(v) for k, v in d.items() if k and v is not None})
    except Exception:
        pass
    return g


def save_glossary(items: dict[str, str]) -> dict:
    GLOSSARY_FILE.parent.mkdir(parents=True, exist_ok=True)
    GLOSSARY_FILE.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"ok": True, "count": len(items)}


def _run(cmd: list[str], timeout: int = 1800) -> tuple[int, str, str]:
    from backend import procs
    return procs.run(cmd, timeout=timeout)


def probe_video(video: Path) -> dict:
    code, out, _ = _run([str(FFPROBE), "-v", "error", "-show_entries",
                         "stream=index,codec_type,codec_name,width,height,r_frame_rate,duration:format=duration",
                         "-of", "json", str(video)], timeout=60)
    if code != 0:
        return {"width": 1920, "height": 1080, "duration": 0.0, "has_audio": False}
    try:
        d = json.loads(out or "{}")
    except Exception:
        return {"width": 1920, "height": 1080, "duration": 0.0, "has_audio": False}
    streams = d.get("streams") or []
    vs = next((s for s in streams if s.get("codec_type") == "video"), {})
    au = next((s for s in streams if s.get("codec_type") == "audio"), {})
    dur = 0.0
    try:
        dur = float((d.get("format") or {}).get("duration") or vs.get("duration") or 0)
    except (TypeError, ValueError):
        pass
    return {
        "width": int(vs.get("width") or 1920),
        "height": int(vs.get("height") or 1080),
        "duration": dur,
        "has_audio": bool(au),
        "channels": int(au.get("channels") or 2),
    }


def _silence_ranges(video: Path, noise_db: float = -35.0, min_dur: float = 0.35) -> list[tuple[float, float]]:
    """用 silencedetect 标出静音区间，用于剔除 Whisper 在无语音处的幻觉字幕。"""
    code, _, err = _run([str(FFMPEG), "-hide_banner", "-nostats", "-i", str(video),
                         "-af", f"silencedetect=noise={noise_db}dB:d={min_dur}", "-f", "null", "-"],
                        timeout=1800)
    if code != 0:
        return []
    starts: list[float] = []
    ranges: list[tuple[float, float]] = []
    for line in err.splitlines():
        m1 = re.search(r"silence_start:\s*([0-9.]+)", line)
        m2 = re.search(r"silence_end:\s*([0-9.]+)", line)
        if m1:
            starts.append(float(m1.group(1)))
        elif m2 and starts:
            ranges.append((starts.pop(0), float(m2.group(1))))
    return ranges


def _in_silence(cue: dict, ranges: list[tuple[float, float]], tol: float = 0.08) -> bool:
    s, e = float(cue.get("start", 0)), float(cue.get("end", 0))
    if e <= s:
        return True
    for a, b in ranges:
        if s >= a - tol and e <= b + tol:
            return True
    return False


def apply_glossary(text: str, glossary: dict[str, str] | None = None) -> str:
    g = glossary if glossary is not None else load_glossary()
    t = str(text or "")
    for wrong, right in DEFAULT_FIXES.items():
        if wrong:
            t = t.replace(wrong, right)
    # 长词优先替换，避免局部覆盖；只替换中文 ASR 纠错词，英文专名留给翻译/审片阶段
    for wrong in sorted((k for k in g if k and ord(k[0]) > 127), key=len, reverse=True):
        if g[wrong]:
            t = t.replace(wrong, g[wrong])
    return re.sub(r"\s+", " ", t).strip()


def _split_long_cue(cue: dict, max_chars: int = 26) -> list[dict]:
    """按标点/长度把过长字幕拆成 1~2 行可读节奏，时间按字数比例分摊。"""
    text = str(cue.get("text") or "").strip()
    if len(text) <= max_chars:
        return [cue]
    punct = re.compile(r"(?<=[，,、；;：:])\s*")
    parts = [p.strip() for p in punct.split(text) if p.strip()]
    if len(parts) <= 1:
        # 无标点则按逗号长度硬切
        mid = len(text) // 2
        parts = [text[:mid], text[mid:]]
    merged: list[str] = []
    for p in parts:
        if merged and len(merged[-1]) + len(p) <= max_chars:
            merged[-1] += p
        else:
            merged.append(p)
    if len(merged) <= 1:
        return [cue]
    s, e = float(cue["start"]), float(cue["end"])
    total = sum(len(x) for x in merged) or 1
    out = []
    cur = s
    for p in merged:
        d = (e - s) * len(p) / total
        out.append({**cue, "start": round(cur, 3), "end": round(cur + d, 3), "text": p})
        cur += d
    return out


def clean_cues(segs: list[dict], video: Path | None = None,
               vad_filter: bool = True, glossary: dict[str, str] | None = None,
               max_chars: int = 26) -> tuple[list[dict], dict]:
    """规范化时间轴 → VAD 幻觉过滤 → 品牌词纠错 → 长句拆行 → 质检摘要。"""
    g = glossary if glossary is not None else load_glossary()
    raw = []
    for s in segs or []:
        try:
            st, en = float(s.get("start", 0)), float(s.get("end", 0))
        except (TypeError, ValueError):
            continue
        txt = apply_glossary(s.get("text"), g)
        if en <= st or not txt:
            continue
        raw.append({"start": round(st, 3), "end": round(en, 3), "text": txt,
                    "source": s.get("source", "asr"), "translated": s.get("translated", "")})
    raw.sort(key=lambda x: (x["start"], x["end"]))
    # 合并重叠
    merged: list[dict] = []
    for c in raw:
        if merged and c["start"] < merged[-1]["end"] and c["text"] == merged[-1]["text"]:
            merged[-1]["end"] = max(merged[-1]["end"], c["end"])
            continue
        merged.append(c)

    silences = _silence_ranges(video) if (vad_filter and video and video.is_file()) else []
    dropped = 0
    if silences:
        before = len(merged)
        merged = [c for c in merged if not _in_silence(c, silences)]
        dropped = before - len(merged)
        # 保留至少一条，防止误杀整段
        if not merged and before:
            merged = [c for c in raw][:1]
            dropped = before - 1

    cleaned = []
    for c in merged:
        cleaned.extend(_split_long_cue(c, max_chars))
    return cleaned, {"raw": len(segs or []), "vadDropped": dropped, "silenceRanges": len(silences), "final": len(cleaned)}


def write_cues_json(cues: list[dict], path: Path, meta: dict | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"meta": meta or {}, "cues": cues}, ensure_ascii=False, indent=1), encoding="utf-8")


def load_cues_json(path: Path) -> list[dict]:
    d = json.loads(path.read_text(encoding="utf-8-sig"))
    return d.get("cues", []) if isinstance(d, dict) else (d if isinstance(d, list) else [])


def _srt_time(sec: float) -> str:
    ms = max(0, int(round(float(sec) * 1000)))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _ass_time(sec: float) -> str:
    cs = max(0, int(round(float(sec) * 100)))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def write_srt(cues: list[dict], path: Path, bilingual: bool = False, target: str = "translated") -> None:
    parts = []
    for i, c in enumerate(cues, 1):
        src = str(c.get("text") or "").strip()
        tr = str(c.get(target) or c.get("translated") or "").strip()
        body = f"{src}\n{tr}" if bilingual and tr and tr != src else (tr or src)
        parts.append(f"{i}\n{_srt_time(c['start'])} --> {_srt_time(c['end'])}\n{body}\n")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(parts), encoding="utf-8")


def write_txt(cues: list[dict], path: Path, bilingual: bool = False) -> None:
    lines = []
    for c in cues:
        src = str(c.get("text") or "").strip()
        tr = str(c.get("translated") or "").strip()
        if bilingual and tr:
            lines.append(f"[{_srt_time(c['start'])}] {src}")
            lines.append(tr)
        else:
            lines.append(f"[{_srt_time(c['start'])}] {tr or src}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _wrap_ass(line: str, font_size: int, width: int) -> str:
    """按估算像素宽度换行，避免字幕超出画面。"""
    if not line:
        return ""
    max_px = max(120, width * 0.86)
    em = max(6.0, font_size * 0.52)
    out, cur, px = [], "", 0.0
    for ch in line:
        cw = font_size if ord(ch) > 0x2E80 else em * 0.62
        if cur and px + cw > max_px:
            out.append(cur)
            cur, px = ch, cw
        else:
            cur += ch
            px += cw
    if cur:
        out.append(cur)
    return r"\N".join(out)


def write_ass(cues: list[dict], path: Path, width: int = 1920, height: int = 1080,
              mode: str = "bilingual", top_size: int | None = None,
              bottom_size: int | None = None, margin_bottom: int | None = None,
              font_size: int | None = None, avoid_burned: bool = False) -> None:
    """生成 PlayRes 与视频分辨率一致的 ASS，字号即真实像素。

    mode: bilingual（原文在上、译文在下，上下分离）/ translated / original
    font_size: 用户指定的字号（像素），留空按画面高度自适应。
    avoid_burned: 原片底部已有硬字幕时整体上移，避免译文压住原字幕。
    """
    fs_tr = int(font_size or top_size or max(28, round(height * 0.050)))
    fs_tr = max(16, min(120, fs_tr))
    fs_src = int(bottom_size or round(fs_tr * 0.92))
    fs_src = max(14, min(120, fs_src))
    mb = int(margin_bottom or max(28, round(height * 0.055)))
    if avoid_burned:
        mb = max(mb, int(height * 0.22))
    # ASS 颜色为 &HAABBGGRR
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Main,Microsoft YaHei,{fs_tr},&H00FFFFFF,&H00FFFFFF,&H00000000,&H78000000,-1,0,0,0,100,100,0,0,3,2,0,2,40,40,0,1
Style: Orig,Microsoft YaHei,{fs_src},&H00F2F2F2,&H00FFFFFF,&H00000000,&H70000000,0,0,0,0,100,100,0,0,3,1.5,0,2,40,40,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    cx = width // 2
    y_bottom = height - mb
    line_h_tr = max(18, int(fs_tr * 1.28))
    line_h_src = max(16, int(fs_src * 1.28))
    gap = max(8, int(fs_tr * 0.30))
    lines = [header]
    for c in cues:
        src = str(c.get("text") or "").strip()
        tr = str(c.get("translated") or "").strip()
        t0, t1 = _ass_time(c["start"]), _ass_time(c["end"])
        if mode == "original":
            body = r"{\an2\pos(" + f"{cx},{y_bottom}" + r")\fs" + str(fs_tr) + "}" + _wrap_ass(src, fs_tr, width)
            lines.append(f"Dialogue: 0,{t0},{t1},Main,,0,0,0,,{body}\n")
        elif mode == "translated":
            body = r"{\an2\pos(" + f"{cx},{y_bottom}" + r")\fs" + str(fs_tr) + "}" + _wrap_ass(tr or src, fs_tr, width)
            lines.append(f"Dialogue: 0,{t0},{t1},Main,,0,0,0,,{body}\n")
        elif tr and tr != src:
            # 上下分离：原文在上、译文在下，两条独立事件按实际行数计算间距，绝不互相覆盖
            tr_wrapped = _wrap_ass(tr, fs_tr, width)
            tr_rows = tr_wrapped.count(r"\N") + 1
            src_wrapped = _wrap_ass(src, fs_src, width)
            src_rows = src_wrapped.count(r"\N") + 1
            y_src = max(int(fs_src * (src_rows + 1)), y_bottom - tr_rows * line_h_tr - gap)
            body_src = r"{\an2\pos(" + f"{cx},{y_src}" + r")\fs" + str(fs_src) + r"\b0}" + src_wrapped
            body_tr = r"{\an2\pos(" + f"{cx},{y_bottom}" + r")\fs" + str(fs_tr) + r"\b1}" + tr_wrapped
            lines.append(f"Dialogue: 0,{t0},{t1},Orig,,0,0,0,,{body_src}\n")
            lines.append(f"Dialogue: 0,{t0},{t1},Main,,0,0,0,,{body_tr}\n")
        else:
            body = r"{\an2\pos(" + f"{cx},{y_bottom}" + r")\fs" + str(fs_tr) + "}" + _wrap_ass(src, fs_tr, width)
            lines.append(f"Dialogue: 0,{t0},{t1},Main,,0,0,0,,{body}\n")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(lines), encoding="utf-8-sig")


def burn_subtitles(video: Path, ass: Path, out: Path, crf: int = 20,
                   preset: str = "veryfast", on_progress=None) -> Path:
    """用 libass 烧录硬字幕。ASS 先落到纯 ASCII 临时路径，规避 Windows 中文路径下滤镜解析失败。"""
    if not FFMPEG.is_file():
        raise RuntimeError("未找到内置 ffmpeg.exe")
    # 保留原音轨与视频编码参数，只重编码视频流；-copyts 会引发时间戳偏移，此处不使用
    tmp_dir = Path(tempfile.mkdtemp(prefix="sy_ass_"))
    tmp_ass = tmp_dir / "sub.ass"
    try:
        shutil.copyfile(ass, tmp_ass)
        ass_arg = str(tmp_ass).replace("\\", "/").replace(":", r"\:")
        cmd = [str(FFMPEG), "-y", "-hide_banner", "-loglevel", "error",
               "-i", str(video), "-vf", f"ass='{ass_arg}'",
               "-c:v", "libx264", "-preset", preset, "-crf", str(crf),
               "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart", str(out)]
        if on_progress:
            on_progress("正在烧录硬字幕成片…", 88)
        code, _, err = _run(cmd, timeout=7200)
        if code != 0 or not out.is_file() or out.stat().st_size == 0:
            raise RuntimeError(f"字幕烧录失败：{(err or '')[-400:]}")
        return out
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def llm_translate(cues: list[dict], cfg: dict, on_progress=None) -> list[dict]:
    """OpenAI 兼容端点逐句精译；未配置 baseUrl/key 时由调用方回退 Argos。"""
    base = str(cfg.get("baseUrl") or "").rstrip("/")
    key = str(cfg.get("apiKey") or "")
    model = str(cfg.get("model") or "deepseek-chat")
    if not base or not key:
        raise RuntimeError("未配置精译接口")
    glossary = load_glossary()
    terms = "；".join(f"{k}=>{v}" for k, v in list(glossary.items())[:30])
    out = []
    total = max(1, len(cues))
    for i, c in enumerate(cues, 1):
        src = str(c.get("text") or "").strip()
        if not src:
            out.append(c)
            continue
        prompt = (
            "你是字幕翻译专家。把下面这一句字幕准确、口语化地译成目标语言，只输出译文一行，"
            "不要解释、不要加引号、不要改时间轴。保持专有名词与品牌术语一致。"
            f"术语表：{terms}\n目标语言：{cfg.get('targetLabel') or '中文'}\n原句：{src}"
        )
        body = json.dumps({"model": model, "temperature": 0.2,
                           "messages": [{"role": "user", "content": prompt}]},
                          ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            base + "/chat/completions", data=body, method="POST",
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
        with urllib.request.urlopen(req, timeout=45) as resp:
            d = json.loads(resp.read().decode("utf-8"))
        tr = ((d.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        tr = str(tr).strip().strip('"').strip()
        out.append({**c, "translated": tr or src})
        if on_progress and (i % 3 == 0 or i == total):
            on_progress(f"精译 {i}/{total} 句…", 62 + int(i * 25 / total))
    return out


def qc_report(cues: list[dict], video: Path | None = None) -> dict:
    issues = []
    for i, c in enumerate(cues, 1):
        if not str(c.get("translated") or "").strip():
            issues.append(f"#{i} 译文为空")
        if c["end"] - c["start"] < 0.25:
            issues.append(f"#{i} 时长过短（{c['end'] - c['start']:.2f}s）")
        if i > 1 and c["start"] < cues[i - 2]["end"] - 0.02:
            issues.append(f"#{i} 与前一条时间重叠")
    return {"cues": len(cues), "issues": issues[:30], "issueCount": len(issues),
            "duration": probe_video(video)["duration"] if video else 0}


def _chat_completion(prompt: str, cfg: dict, timeout: int = 60) -> str:
    """OpenAI 兼容文本补全，供「AI 文字纠错」与「AI 逐句精译」共用。"""
    base = str(cfg.get("baseUrl") or "").rstrip("/")
    key = str(cfg.get("apiKey") or "")
    model = str(cfg.get("model") or "deepseek-chat")
    if not base or not key:
        raise RuntimeError("未配置 AI 接口，请在「术语表与 AI 纠错/精译接口」填写 Base URL 与 API Key")
    body = json.dumps({"model": model, "temperature": 0.1,
                       "messages": [{"role": "user", "content": prompt}]},
                      ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        base + "/chat/completions", data=body, method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        d = json.loads(resp.read().decode("utf-8"))
    return str(((d.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()


def proofread_text(text: str, cfg: dict | None = None) -> str:
    """AI 文字纠错接口：纠正错别字、同音字、品牌专名与标点，不改原意。

    可直接被外部程序调用，也可通过 POST /api/vtranslate/proofread 调用。
    """
    src = str(text or "").strip()
    if not src:
        return ""
    cfg = cfg or {}
    glossary = load_glossary()
    terms = "；".join(f"{k}=>{v}" for k, v in list(glossary.items())[:40])
    prompt = (
        "你是中文/英文字幕文字校对专家。只纠正错别字、同音字、形近字、品牌专名与标点，"
        "严格保持原有语序、句数、换行和时间信息不变，不要翻译、不要润色扩写、不要解释，"
        "只输出纠错后的纯文本。\n"
        f"品牌与术语对照表：{terms}\n"
        f"待纠错文本：\n{src}"
    )
    out = _chat_completion(prompt, cfg).strip()
    # 去掉模型可能包裹的代码块或引号
    out = re.sub(r"^```(?:json|text)?\s*|\s*```$", "", out).strip()
    return out.strip('"').strip() or src


def llm_proofread(cues: list[dict], cfg: dict | None = None, on_progress=None) -> list[dict]:
    """按句调用 AI 文字纠错，严格保持 start/end/translated 与时间轴不变。"""
    if not cues:
        return []
    cfg = cfg or {}
    glossary = load_glossary()
    terms = "；".join(f"{k}=>{v}" for k, v in list(glossary.items())[:40])
    src_lines = [str(c.get("text") or "").strip() for c in cues]
    numbered = "\n".join(f"{i + 1}. {t}" for i, t in enumerate(src_lines) if t)
    prompt = (
        "你是字幕文字校对专家。逐句纠正错别字、同音字、品牌专名与标点，保持每句原意、"
        "句序和条数完全不变，不要翻译、不要解释、不要改时间轴。\n"
        "严格输出 JSON 数组，形如 [\"第1句纠错结果\", \"第2句纠错结果\"]，数组长度与输入一致。\n"
        f"品牌与术语对照表：{terms}\n"
        f"待纠错字幕：\n{numbered}"
    )
    if on_progress:
        on_progress("AI 文字纠错中…", 40)
    raw = _chat_completion(prompt, cfg, timeout=90)
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw).strip()
    fixed: list[str] = []
    try:
        arr = json.loads(raw)
        if isinstance(arr, list):
            fixed = [str(x).strip() for x in arr]
    except Exception:
        fixed = [x.strip() for x in raw.splitlines() if x.strip()]
    out = []
    for i, c in enumerate(cues):
        text = fixed[i] if i < len(fixed) and fixed[i] else src_lines[i]
        out.append({**c, "text": text})
    if on_progress:
        on_progress("AI 文字纠错完成", 85)
    return out
