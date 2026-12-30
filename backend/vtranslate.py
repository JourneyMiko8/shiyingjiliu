"""拾影·集流 —— 全本地视频字幕翻译（仅导出一份 SRT / TXT 译文）。

与原音轨严格对齐，全程离线：
  1. 字幕来源优先级：内嵌软字幕轨（天然与音轨同步）→ 本地 faster-whisper
     对原音轨语音识别（时间戳直接来自音轨）→ 仅在无音轨时用画面硬字幕 OCR 兜底；
  2. 逐段保留原始 start/end 时间戳，只把原文替换为译文，不重排、不拉伸、不配音；
  3. Argos CTranslate2 离线翻译（中英双向，组件中心安装）；
  4. 仅导出一份译文 .srt 或 .txt（可选双语对照），不生成 MP4。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
import zipfile
from pathlib import Path

import numpy as np

from backend import guanliu as g
from backend import subkit as sk

ROOT = g.ROOT
DATA = g.DATA
VT_DIR = DATA / "vtranslate"
OUT_DIR = VT_DIR / "output"
TRANS_DIR = ROOT / "components" / "translate"
TASKS_FILE = VT_DIR / "tasks.json"
WHISPER_DIR = g.RUNTIME / "whisper"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_LOCK = threading.Lock()
_TASKS: list[dict] = []
_OCR = None
_ARGOS = None
_ARGOS_PACKS: dict[tuple[str, str], object] = {}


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
        VT_DIR.mkdir(parents=True, exist_ok=True)
        TASKS_FILE.write_text(json.dumps(_TASKS, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass


_load()


def _set(t: dict, **kw):
    with _LOCK:
        t.update(kw)
    _save()


def _snapshot() -> list[dict]:
    with _LOCK:
        return [dict(t) for t in _TASKS]


def _run(cmd: list[str], timeout: int = 1800, cwd: Path | None = None) -> tuple[int, str, str]:
    from backend import procs
    return procs.run(cmd, timeout=timeout, cwd=str(cwd) if cwd else None)


def _ensure_argos():
    """把组件中心的 .argosmodel 解压为 Argos 标准包目录，并修复中文路径下的 SentencePiece 加载。"""
    import json
    pkgs = TRANS_DIR / "pkgs"
    pkgs.mkdir(parents=True, exist_ok=True)
    for model in TRANS_DIR.glob("*.argosmodel"):
        with zipfile.ZipFile(model) as z:
            roots = {n.split("/")[0] for n in z.namelist() if "/" in n}
            for root in roots:
                meta = pkgs / root / "metadata.json"
                if not meta.is_file():
                    z.extractall(pkgs)
                    meta = pkgs / root / "metadata.json"
                if not meta.is_file():
                    continue
                info = json.loads(meta.read_text(encoding="utf-8"))
                std = f"translate-{info['from_code']}_{info['to_code']}-{info.get('package_version', '1_9')}"
                if not (pkgs / std / "metadata.json").is_file():
                    (pkgs / root).rename(pkgs / std)
                elif root != std and (pkgs / root).is_dir():
                    # 标准目录已存在时删除 .argosmodel 解压出的重复目录，避免占用双倍空间
                    import shutil
                    shutil.rmtree(pkgs / root, ignore_errors=True)
    os.environ["ARGOS_PACKAGES_DIR"] = str(pkgs)
    # 离线分句由 _LocalSentencizer 提供，避免加载 Stanza/Torch 重型依赖（约 0.7 GB）
    import sys
    import types
    if "stanza" not in sys.modules:
        try:
            import stanza  # noqa: F401
        except Exception:
            _stub = types.ModuleType("stanza")
            _stub.Pipeline = lambda *a, **kw: (_ for _ in ()).throw(
                RuntimeError("已使用内置离线分句器，无需 Stanza 模型"))
            sys.modules["stanza"] = _stub
    import argostranslate.translate
    import argostranslate.tokenizer as _tok
    # Windows 中文路径下 sentencepiece 的 C++ 文件加载会报 NOT_FOUND，改为从内存加载 model_proto
    if not getattr(_tok.SentencePieceTokenizer, "_wb_patched", False):
        _orig_lazy = _tok.SentencePieceTokenizer.lazy_processor

        def _lazy_processor(self):
            if self.processor is None:
                try:
                    self.processor = _tok.spm.SentencePieceProcessor(model_file=str(self.model_file))
                except RuntimeError:
                    self.processor = _tok.spm.SentencePieceProcessor(model_proto=self.model_file.read_bytes())
            return self.processor

        _tok.SentencePieceTokenizer.lazy_processor = _lazy_processor
        _tok.SentencePieceTokenizer._wb_patched = True
    argostranslate.translate.get_installed_languages.cache_clear()
    return argostranslate.translate


class _LocalSentencizer:
    """离线分句器：按标点与长度切分，不触发 Stanza/MiniSBD 联网下载。"""

    def split_sentences(self, text: str) -> list[str]:
        parts = [p.strip() for p in re.split(r"(?<=[。！？!?；;])\s*|\n+", str(text or "")) if p.strip()]
        out: list[str] = []
        for part in parts:
            while len(part) > 180:
                out.append(part[:180])
                part = part[180:]
            if part:
                out.append(part)
        return out or [""]


def _argos_pair(src: str, dst: str):
    global _ARGOS, _ARGOS_PACKS
    key = (src, dst)
    if key in _ARGOS_PACKS and _ARGOS_PACKS[key]:
        return _ARGOS_PACKS[key]
    if _ARGOS is None:
        _ARGOS = _ensure_argos()
    langs = _ARGOS.get_installed_languages()
    for pkg in langs:
        if pkg.code == src:
            for target in langs:
                if target.code == dst:
                    tr = pkg.get_translation(target)
                    if tr:
                        local_sbd = _LocalSentencizer()
                        tr.sentencizer = local_sbd
                        if hasattr(tr, "underlying"):
                            tr.underlying.sentencizer = local_sbd
                        _ARGOS_PACKS[key] = tr
                        return tr
    return None


def _llm_cfg() -> dict:
    try:
        d = json.loads((DATA / "settings.json").read_text(encoding="utf-8-sig"))
        return d.get("translateLLM") or {}
    except Exception:
        return {}


def vt_status() -> dict:
    en2zh = (TRANS_DIR / "translate-en_zh-1_9.argosmodel").is_file()
    zh2en = (TRANS_DIR / "translate-zh_en-1_9.argosmodel").is_file()
    llm = _llm_cfg()
    return {
        "ok": True,
        "outDir": str(OUT_DIR),
        "models": {"en2zh": en2zh, "zh2en": zh2en},
        "ocr": True,
        "burn": (g.RUNTIME / "ffmpeg.exe").is_file(),
        "llmReady": bool(llm.get("baseUrl") and llm.get("apiKey")),
        "llmModel": llm.get("model") or "",
        "glossaryCount": len(sk.load_glossary()),
        "tasks": _snapshot(),
        "langs": [{"id": "zh", "label": "中文"}, {"id": "en", "label": "英语"},
                  {"id": "ja", "label": "日语（AI 精译）"}, {"id": "ko", "label": "韩语（AI 精译）"}],
        "sources": [
            {"id": "auto", "label": "自动（软字幕 → 原音轨识别 → 无音轨时 OCR）"},
            {"id": "subtitle", "label": "仅内嵌软字幕轨"},
            {"id": "asr", "label": "仅原音轨本地语音识别（FunASR）"},
            {"id": "ocr", "label": "仅画面硬字幕 OCR（仅识别底部字幕区）"},
        ],
        "engines": [
            {"id": "auto", "label": "自动（有精译接口优先精译，否则离线 Argos）"},
            {"id": "argos", "label": "离线 Argos 快速翻译"},
            {"id": "llm", "label": "AI 逐句精译（可在设置中配置接口）"},
        ],
        "outputs": [
            {"id": "all", "label": "全套：译文硬字幕成片 + SRT/TXT"},
            {"id": "burn_translated", "label": "仅译文硬字幕成片"},
            {"id": "srt", "label": "仅 SRT 字幕"},
            {"id": "txt", "label": "仅 TXT 文本"},
        ],
    }


def _parse_srt(text: str) -> list[dict]:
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


def _soft_subtitles(video: Path, work: Path, on_progress) -> list[dict]:
    code, out, _ = _run([str(g.RUNTIME / "ffprobe.exe"), "-v", "error", "-select_streams", "s",
                         "-show_entries", "stream=index", "-of", "json", str(video)], timeout=60)
    if code != 0:
        return []
    try:
        streams = json.loads(out or "{}").get("streams") or []
    except Exception:
        return []
    if not streams:
        return []
    srt = work / "src.srt"
    code, _, _ = _run([str(g.RUNTIME / "ffmpeg.exe"), "-y", "-hide_banner", "-loglevel", "error",
                       "-i", str(video), "-map", "0:s:0", str(srt)], timeout=600)
    if code == 0 and srt.is_file():
        segs = _parse_srt(srt.read_text(encoding="utf-8-sig", errors="ignore"))
        if segs:
            on_progress(f"已提取内嵌字幕（{len(segs)} 段，与原音轨同步）", 30)
            return segs
    return []


def _has_audio(video: Path) -> bool:
    from backend import procs
    code, out, _ = procs.run([str(g.RUNTIME / "ffprobe.exe"), "-v", "error", "-select_streams", "a",
                               "-show_entries", "stream=index", "-of", "csv=p=0", str(video)], timeout=60)
    return bool((out or "").strip())


def _probe_duration(video: Path) -> float:
    from backend import procs
    code, out, _ = procs.run([str(g.RUNTIME / "ffprobe.exe"), "-v", "error", "-show_entries", "format=duration",
                               "-of", "default=nw=1:nk=1", str(video)], timeout=60)
    try:
        return float((out or "").strip())
    except ValueError:
        return 0.0


def _ocr_engine():
    global _OCR
    if _OCR is None:
        from rapidocr_onnxruntime import RapidOCR
        _OCR = RapidOCR()
    return _OCR


def _burned_subtitles(video: Path, duration: float, on_progress) -> list[dict]:
    """仅用于无音轨素材：按 0.8 秒抽帧 OCR 合并连续相同字幕。"""
    if duration <= 0:
        return []
    ff = str(g.RUNTIME / "ffmpeg.exe")
    step = 0.8
    total = min(600, int(duration / step) + 1)
    from backend import ocr_subtitle
    ocr = _ocr_engine()
    import cv2
    raw = []
    for i in range(total):
        t = round(i * step, 2)
        if on_progress and i % 10 == 0:
            on_progress(f"识别画面字幕 {i}/{total} 帧…", 12 + int(i * 22 / max(1, total)))
        from backend import procs
        code, raw_out, _ = procs.run([ff, "-hide_banner", "-loglevel", "error", "-ss", str(t), "-i", str(video),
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


def _whisper_asr(wav: Path, model_size: str, on_progress) -> list[dict]:
    if not os.environ.get("HF_ENDPOINT"):
        os.environ["HF_ENDPOINT"] = "https://hf-mirror.com"
    from faster_whisper import WhisperModel
    on_progress(f"加载本地语音模型（{model_size}）…", 18)
    engine = WhisperModel(model_size, device="cpu", compute_type="int8", download_root=str(WHISPER_DIR))
    segs, _ = engine.transcribe(
        str(wav), beam_size=5, vad_filter=True,
        condition_on_previous_text=True,
    )
    return [
        {"start": float(s.start or 0), "end": float(s.end or 0), "text": (s.text or "").strip(), "source": "asr"}
        for s in segs if (s.text or "").strip()
    ]


def _srt_time(sec: float) -> str:
    ms = max(0, int(round(sec * 1000)))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _clean_text(txt: str) -> str:
    txt = re.sub(r"\s+", " ", str(txt or "")).strip()
    # 修正常见中英混排/中文字符间多余空格
    txt = re.sub(r"(?<=[\u4e00-\u9fff，。！？；：、])\s+(?=[\u4e00-\u9fff，。！？；：、])", "", txt)
    txt = re.sub(r"\s+([，。！？；：、])", r"\1", txt)
    return txt.strip()


def write_srt(segs: list[dict], path: Path, bilingual: bool = False) -> None:
    parts = []
    for i, s in enumerate(segs, 1):
        tr = _clean_text(s.get("translated") or s["text"])
        if bilingual and s.get("translated"):
            body = f"{_clean_text(s['text'])}\n{tr}"
        else:
            body = tr
        parts.append(f"{i}\n{_srt_time(float(s['start']))} --> {_srt_time(float(s['end']))}\n{body}\n")
    path.write_text("\n".join(parts), encoding="utf-8")


def write_txt(segs: list[dict], path: Path, bilingual: bool = False) -> None:
    lines = []
    for s in segs:
        tr = _clean_text(s.get("translated") or s["text"])
        if bilingual and s.get("translated"):
            lines.append(f"[{_srt_time(float(s['start']))}] {_clean_text(s['text'])}")
            lines.append(tr)
        else:
            lines.append(tr)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


LANG_LABELS = {"zh": "中文", "en": "英语", "ja": "日语", "ko": "韩语"}


def _detect_lang(text: str) -> str:
    kana = len(re.findall(r"[\u3040-\u30ff]", text))
    hangul = len(re.findall(r"[\uac00-\ud7af]", text))
    if kana > 1:
        return "ja"
    if hangul > 1:
        return "ko"
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    return "zh" if cjk >= latin else "en"


def _argos_translate_protected(pkg, text: str, glossary: dict[str, str]) -> str:
    """翻译前把品牌/平台术语替换为占位符，译后还原，避免机翻把专名音译错。"""
    keys = sorted((k for k in glossary if k and ord(k[0]) > 127 and k in text), key=len, reverse=True)
    tokens: dict[str, str] = {}
    tmp = text
    letters = "ABCDEFGHJKLMNPQRSTUVWXYZ"
    for i, k in enumerate(keys[:20]):
        tok = "ZTERM" + letters[i % len(letters)] + "Z"
        tmp = tmp.replace(k, tok)
        tokens[tok] = glossary[k]
    out = pkg.translate(tmp)
    for tok, val in tokens.items():
        out = re.sub(r"[Zz]\s*[Tt][Ee][Rr][Mm]\s*" + tok[5] + r"\s*[Zz]", val, out)
        out = re.sub(re.escape(tok), val, out, flags=re.I)
    return out


def translate_segments(segs: list[dict], target: str, on_progress) -> list[dict]:
    """逐段翻译，严格保留 start/end；术语占位保护 + 同句缓存。"""
    if target == "auto":
        det = _detect_lang(" ".join(s["text"] for s in segs[:10]))
        target = "en" if det == "zh" else "zh"
    glossary = sk.load_glossary()
    cache: dict[tuple[str, str], str] = {}
    out = []
    total = max(1, len(segs))
    for i, s in enumerate(segs, 1):
        src_text = _clean_text(s["text"])
        src = _detect_lang(src_text)
        if src == target or not src_text:
            tr = src_text
        else:
            ck = (src, src_text)
            if ck in cache:
                tr = cache[ck]
            else:
                pkg = _argos_pair(src, target)
                if pkg is None:
                    raise RuntimeError(f"缺少 {src}→{target} 离线翻译模型文件，请重新解压完整绿色版（翻译模型已随包内置）")
                tr = _clean_text(_argos_translate_protected(pkg, src_text, glossary))
                cache[ck] = tr
        out.append({**s, "text": src_text, "translated": tr or src_text})
        if on_progress and (i % 3 == 0 or i == total):
            on_progress(f"离线翻译 {i}/{total} 段…", 55 + int(i * 35 / total))
    return out


def vt_start(file: str, target: str = "auto", source: str = "auto",
             model: str = "base", format: str = "srt", bilingual: bool = True,
             engine: str = "auto", output: str = "all", vadFilter: bool = True,
             maxChars: int = 26, crf: int = 20, fontSize: int = 0,
             avoidBurned: bool = False) -> dict:
    src = Path(str(file or "").strip().strip('"'))
    if not src.is_file():
        raise FileNotFoundError(f"视频文件不存在：{src}")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    ext = ".txt" if str(format).lower() == "txt" else ".srt"
    stem = re.sub(r'[\\/:*?"<>|\r\n\t]', "_", src.stem)[:70]
    base = OUT_DIR / stem
    n = 1
    safe_stem = re.sub(r'[\\/:*?"<>|\r\n\t]', "_", src.stem)[:60]
    while (OUT_DIR / f"{stem}_译文{ext}").exists() or (OUT_DIR / f"{stem}_核对表.json").exists():
        stem = f"{safe_stem}({n})"
        n += 1
        if n > 99:
            break
    out = OUT_DIR / f"{stem}_译文{ext}"
    task = {
        "id": f"v{int(time.time() * 1000)}_{threading.get_ident() % 1000}",
        "file": str(src), "name": src.name, "stem": stem,
        "out": str(out), "txt": str(OUT_DIR / f"{stem}_译文.txt"),
        "srt": str(OUT_DIR / f"{stem}_译文.srt"),
        "cues": str(OUT_DIR / f"{stem}_核对表.json"),
        "ass": "", "mp4": "", "report": "",
        "format": ext.lstrip("."), "bilingual": bool(bilingual),
        "target": target, "source": source, "model": model,
        "engine": engine, "output": output,
        "vadFilter": bool(vadFilter), "maxChars": int(maxChars), "crf": int(crf),
        "fontSize": max(0, min(120, int(fontSize or 0))), "avoidBurned": bool(avoidBurned),
        "status": "running", "step": "准备中…", "percent": 2,
        "usedSource": "", "usedEngine": "", "segments": 0,
        "qc": {}, "error": "", "created": int(time.time() * 1000),
    }
    with _LOCK:
        _TASKS.insert(0, task)
    _save()
    threading.Thread(target=_worker, args=(task,), daemon=True).start()
    return dict(task)


def _translate_cues(cues: list[dict], target: str, engine: str, on_progress) -> tuple[list[dict], str]:
    llm = _llm_cfg()
    has_llm = bool(llm.get("baseUrl") and llm.get("apiKey"))
    # 日语/韩语及离线 Argos 未覆盖语种统一走 AI 精译
    need_llm = target in ("ja", "ko")
    use_llm = (engine == "llm") or need_llm or (engine == "auto" and has_llm)
    if use_llm:
        if not has_llm:
            raise RuntimeError("日语 / 韩语翻译需配置 AI 精译接口（在「视频翻译 → AI 精译接口」填写 Base URL、API Key 与模型名）")
        target_label = LANG_LABELS.get(target, target)
        return sk.llm_translate(cues, {**llm, "targetLabel": target_label}, on_progress), f"AI 精译（{llm.get('model') or '默认'}）"
    return translate_segments(cues, target, on_progress), "离线 Argos"


def _emit_outputs(t: dict, cues: list[dict], video: Path) -> None:
    stem = t.get("stem") or Path(t["file"]).stem
    out = OUT_DIR / f"{stem}_译文{'.txt' if t.get('format') == 'txt' else '.srt'}"
    srt = OUT_DIR / f"{stem}_译文.srt"
    txt = OUT_DIR / f"{stem}_译文.txt"
    cues_p = OUT_DIR / f"{stem}_核对表.json"
    ass = OUT_DIR / f"{stem}_译文硬字幕.ass"
    report = OUT_DIR / f"{stem}_质检.json"
    mode = t.get("output") or "all"
    bilingual = bool(t.get("bilingual"))

    sk.write_srt(cues, srt, bilingual=bilingual)
    sk.write_txt(cues, txt, bilingual=bilingual)
    sk.write_cues_json(cues, cues_p, {"source": t.get("usedSource"), "engine": t.get("usedEngine"),
                                      "target": t.get("target"), "video": str(video)})
    qc = sk.qc_report(cues, video)
    report.write_text(json.dumps(qc, ensure_ascii=False, indent=1), encoding="utf-8")
    _set(t, out=str(out), srt=str(srt), txt=str(txt), cues=str(cues_p), report=str(report), qc=qc)

    need_burn = mode in ("all", "burn_bilingual", "burn_translated")
    if need_burn:
        info = sk.probe_video(video)
        # 默认只烧录译文字幕：原片自带的外文字幕保持原样，不再叠一层重复原文
        ass_mode = "bilingual" if mode == "burn_bilingual" else "translated"
        sk.write_ass(cues, ass, info["width"], info["height"], mode=ass_mode,
                     font_size=int(t.get("fontSize") or 0) or None,
                     avoid_burned=bool(t.get("avoidBurned")))
        mp4 = OUT_DIR / f"{stem}_{'双语' if ass_mode == 'bilingual' else '译文'}硬字幕.mp4"
        sk.burn_subtitles(video, ass, mp4, crf=int(t.get("crf") or 20))
        _set(t, ass=str(ass), mp4=str(mp4))


def _worker(t: dict):
    work = VT_DIR / "work" / t["id"]
    work.mkdir(parents=True, exist_ok=True)
    out = Path(t["out"])

    def on_progress(step: str, pct: int):
        _set(t, step=step, percent=max(2, min(99, int(pct))))

    try:
        src = Path(t["file"])
        source = t.get("source") or "auto"
        model = t.get("model") or "base"
        segs: list[dict] = []
        used = ""
        audio = _has_audio(src)

        if source in ("auto", "subtitle"):
            segs = _soft_subtitles(src, work, on_progress)
            if segs:
                used = "内嵌字幕轨（与原音轨同步）"
        if not segs and source in ("auto", "asr"):
            if not audio and source == "asr":
                raise RuntimeError("原视频无音轨，无法按原音轨识别；请改用「画面硬字幕 OCR」")
            if audio:
                wav = work / "audio.wav"
                code, _, err = _run([str(g.RUNTIME / "ffmpeg.exe"), "-y", "-hide_banner", "-loglevel", "error",
                                     "-i", str(src), "-vn", "-ac", "1", "-ar", "16000", str(wav)], timeout=1800)
                if code or not wav.is_file():
                    raise RuntimeError(f"抽取原音轨失败：{(err or '')[-300:]}")
                from backend import subtitle as sub
                segs = sub.funasr_segments(wav, "funasr", on_progress)
                if segs:
                    used = "原音轨本地语音识别（FunASR）"
                try:
                    wav.unlink()
                except Exception:
                    pass
        if not segs and source in ("auto", "ocr"):
            segs = _burned_subtitles(src, _probe_duration(src), on_progress)
            if segs:
                used = "画面硬字幕 OCR（无音轨兜底）"
        if not segs:
            raise RuntimeError("未能从原音轨或字幕轨提取内容，请确认视频含人声或字幕")

        on_progress("术语纠错与 VAD 幻觉过滤…", 48)
        cues, stat = sk.clean_cues(segs, src, vad_filter=bool(t.get("vadFilter", True)),
                                   max_chars=int(t.get("maxChars") or 26))
        _set(t, usedSource=used, segments=len(cues), qc={"clean": stat})
        cues, used_engine = _translate_cues(cues, t.get("target") or "auto",
                                            t.get("engine") or "auto", on_progress)
        _set(t, usedEngine=used_engine)
        on_progress("生成核对表与字幕文件…", 90)
        _emit_outputs(t, cues, src)
        _set(t, status="completed", percent=100, step="已完成", error="")
    except Exception as e:
        try:
            if out.is_file() and out.stat().st_size == 0:
                out.unlink()
        except Exception:
            pass
        _set(t, status="failed", step="失败", error=str(e)[-600:])
    finally:
        import shutil
        shutil.rmtree(work, ignore_errors=True)


def vt_cues(task_id: str) -> dict:
    """读取某任务的核对表，供前端逐句编辑。"""
    for t in _TASKS:
        if t.get("id") == task_id:
            p = Path(t.get("cues") or "")
            if p.is_file():
                return {"ok": True, "cues": sk.load_cues_json(p), "task": dict(t)}
            raise FileNotFoundError("核对表尚未生成")
    raise KeyError("任务不存在")


def vt_save_cues(task_id: str, cues: list[dict], reburn: bool = True) -> dict:
    """保存用户在核对页修改后的原文/译文/时间轴，并同步重出 SRT/TXT/ASS/成片。"""
    for t in _TASKS:
        if t.get("id") == task_id:
            p = Path(t.get("cues") or "")
            if not p.is_file():
                raise FileNotFoundError("核对表不存在")
            sk.write_cues_json(cues, p, {"source": t.get("usedSource"), "engine": t.get("usedEngine"),
                                         "target": t.get("target"), "edited": True})
            sk.write_srt(cues, Path(t["srt"]), bilingual=bool(t.get("bilingual")))
            sk.write_txt(cues, Path(t["txt"]), bilingual=bool(t.get("bilingual")))
            qc = sk.qc_report(cues, Path(t["file"]))
            Path(t["report"]).write_text(json.dumps(qc, ensure_ascii=False, indent=1), encoding="utf-8")
            _set(t, qc=qc)
            if reburn and t.get("mp4") and Path(t["file"]).is_file():
                info = sk.probe_video(Path(t["file"]))
                mode = "bilingual" if "双语" in Path(t["mp4"]).name else "translated"
                sk.write_ass(cues, Path(t["ass"]), info["width"], info["height"], mode=mode,
                             font_size=int(t.get("fontSize") or 0) or None,
                             avoid_burned=bool(t.get("avoidBurned")))
                sk.burn_subtitles(Path(t["file"]), Path(t["ass"]), Path(t["mp4"]), crf=int(t.get("crf") or 20))
            return {"ok": True, "qc": qc, "cues": len(cues)}
    raise KeyError("任务不存在")


def vt_glossary(items: dict | None = None) -> dict:
    if items is None:
        return {"ok": True, "items": sk.load_glossary()}
    return sk.save_glossary({str(k): str(v) for k, v in items.items() if str(k).strip()})


def vt_llm_config(cfg: dict | None = None) -> dict:
    p = DATA / "settings.json"
    if cfg is None:
        return {"ok": True, **_llm_cfg()}
    try:
        d = json.loads(p.read_text(encoding="utf-8-sig")) if p.is_file() else {}
    except Exception:
        d = {}
    d["translateLLM"] = {k: str(cfg.get(k) or "") for k in ("baseUrl", "apiKey", "model")}
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"ok": True, **d["translateLLM"]}


def vt_proofread(text: str = "", cues: list[dict] | None = None, cfg: dict | None = None) -> dict:
    """AI 文字纠错统一入口：可纠错任意文本，或纠错核对表中的逐句原文（不改时间轴）。

    HTTP 调用：POST /api/vtranslate/proofread {"text": "..."} 或 {"cues": [...]}
    """
    cfg = cfg or _llm_cfg()
    if cues is not None:
        fixed = sk.llm_proofread(cues, cfg)
        return {"ok": True, "cues": fixed, "count": len(fixed)}
    return {"ok": True, "text": sk.proofread_text(text, cfg), "count": len(str(text or ""))}


def vt_sources(dir_path: str = "") -> dict:
    """列出可选视频路径：优先素材库下载目录，其次指定目录。"""
    cfg_dir = ""
    try:
        cfg_dir = str(json.loads((DATA / "settings.json").read_text(encoding="utf-8-sig")).get("dir") or "")
    except Exception:
        pass
    base = Path(dir_path or cfg_dir or g.DOWNLOADS)
    if not base.is_dir():
        base = g.DOWNLOADS
    out = []
    if base.is_dir():
        for f in sorted(base.rglob("*"), key=lambda x: x.stat().st_mtime if x.is_file() else 0, reverse=True):
            if f.is_file() and f.suffix.lower() in (".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".flv", ".ts", ".mp3", ".wav", ".m4a"):
                out.append({"name": f.name, "path": str(f), "size": f.stat().st_size, "at": int(f.stat().st_mtime * 1000)})
                if len(out) >= 200:
                    break
    return {"ok": True, "dir": str(base), "files": out}


def vt_clear(delete_files: bool = False) -> dict:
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


def vt_delete(ids: list[str], delete_files: bool = False) -> dict:
    """按勾选任务 ID 精确删除翻译任务记录。"""
    want = {str(x) for x in (ids or [])}
    with _LOCK:
        keep = [t for t in _TASKS if str(t.get("id")) not in want]
        files = [t.get("out") for t in _TASKS if str(t.get("id")) in want and t.get("out")] if delete_files else []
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
