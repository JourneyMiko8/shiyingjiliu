"""拾影·集流 —— 本地开源 ASR（FunASR ONNX / Paraformer + FSMN VAD + CT-Transformer 标点恢复）。

借鉴 douyin-live-insights 的本地转写链路，使用 CPU 可运行的量化 ONNX 模型：
  - ASR  ：damo/speech_paraformer-large_asr_nat-zh-cn-16k-common-vocab8404-onnx
  - VAD  ：damo/speech_fsmn_vad_zh-cn-16k-common-onnx
  - 标点 ：damo/punc_ct-transformer_zh-cn-common-vad_realtime-vocab272727-onnx
模型按需从 ModelScope 下载到 components/funasr，全部在本机推理，音频不出本地。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODEL_ROOT = ROOT / "components" / "funasr"
MANIFEST = MODEL_ROOT / "manifest.json"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

REPOS = {
    "asr": "damo/speech_paraformer-large_asr_nat-zh-cn-16k-common-vocab8404-onnx",
    "vad": "damo/speech_fsmn_vad_zh-cn-16k-common-onnx",
    "punc": "damo/punc_ct-transformer_zh-cn-common-vocab272727-onnx",
}
FILES = {
    "asr": [
        ("am.mvn", 10000), ("config.yaml", 1000),
        ("model_quant.onnx", 200_000_000), ("tokens.json", 80_000),
    ],
    "vad": [
        ("am.mvn", 5000), ("config.yaml", 500), ("model_quant.onnx", 400_000),
    ],
    "punc": [
        ("config.yaml", 500), ("model_quant.onnx", 250_000_000), ("tokens.json", 3_000_000),
    ],
}
TOTAL_BYTES = 238_380_216 + 506_744 + 281_877_652 + 11203 + 8040 + 93851 + 2509 + 1215 + 822 + 4207480 + 8_280_697

_LOCK = threading.Lock()
_ENGINE = None


def runtime_ready() -> bool:
    try:
        from funasr_onnx import Paraformer, Fsmn_vad, CT_Transformer  # noqa: F401
        return True
    except Exception:
        return False


def ensure_runtime() -> bool:
    """运行时缺依赖时自动补装（仅首次，走国内镜像）。"""
    if runtime_ready():
        return True
    py = sys.executable
    cmd = [py, "-m", "pip", "install", "--disable-pip-version-check",
           "-i", "https://pypi.tuna.tsinghua.edu.cn/simple",
           "funasr-onnx==0.4.3", "modelscope>=1.20,<2"]
    try:
        p = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                           timeout=600, creationflags=CREATE_NO_WINDOW)
        return p.returncode == 0 and runtime_ready()
    except Exception:
        return False


def model_status() -> dict:
    missing = []
    installed_files = 0
    total_files = sum(len(v) for v in FILES.values())
    for name, items in FILES.items():
        d = MODEL_ROOT / name
        for fn, min_bytes in items:
            f = d / fn
            if f.is_file() and f.stat().st_size >= min_bytes:
                installed_files += 1
            else:
                missing.append(f"{name}/{fn}")
    return {
        "installed": not missing,
        "runtimeReady": runtime_ready(),
        "files": installed_files,
        "totalFiles": total_files,
        "missing": missing,
        "totalMB": round(TOTAL_BYTES / 1024 / 1024),
        "dir": str(MODEL_ROOT),
    }


def _download_file(repo: str, fn: str, dest: Path, min_bytes: int) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and dest.stat().st_size >= min_bytes:
        return
    urls = [
        f"https://modelscope.cn/models/{repo}/resolve/master/{fn}",
        f"https://www.modelscope.cn/models/{repo}/resolve/master/{fn}",
    ]
    last_err = None
    for url in urls:
        part = dest.with_suffix(dest.suffix + ".part")
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "ShiyingJiliu/4.0"})
            with urllib.request.urlopen(req, timeout=120) as r, open(part, "wb") as out:
                shutil.copyfileobj(r, out, length=1024 * 1024)
            if part.stat().st_size < min_bytes:
                raise RuntimeError(f"{fn} 文件不完整（{part.stat().st_size} < {min_bytes}）")
            os.replace(part, dest)
            return
        except Exception as e:
            last_err = e
            try:
                part.unlink(missing_ok=True)
            except Exception:
                pass
    raise RuntimeError(f"下载 {repo}/{fn} 失败：{last_err}")


def asr_install() -> dict:
    """下载三个 ONNX 模型及配套配置文件；可重复调用，已完整文件自动跳过。"""
    st = model_status()
    if st["installed"] and st["runtimeReady"]:
        return {**st, "already": True}
    if not ensure_runtime():
        raise RuntimeError("FunASR ONNX 运行库安装失败，请检查网络后重试")
    for name, items in FILES.items():
        for fn, min_bytes in items:
            _download_file(REPOS[name], fn, MODEL_ROOT / name / fn, min_bytes)
    manifest = {
        "version": "funasr-onnx-0.4.3",
        "models": REPOS,
        "updated": int(time.time()),
    }
    MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return model_status()


class FunASREngine:
    def __init__(self):
        if not runtime_ready():
            raise RuntimeError("FunASR ONNX 运行库不可用，请先安装组件")
        st = model_status()
        if not st["installed"]:
            raise RuntimeError("FunASR 模型未安装完整：" + ", ".join(st["missing"][:4]))
        from funasr_onnx import Paraformer, Fsmn_vad, CT_Transformer
        opts = dict(device_id="-1", intra_op_num_threads=max(2, min(6, (os.cpu_count() or 4) // 2)))
        self.asr = Paraformer(str(MODEL_ROOT / "asr"), quantize=True, batch_size=1, **opts)
        self.vad = Fsmn_vad(str(MODEL_ROOT / "vad"), quantize=True, **opts)
        self.punc = CT_Transformer(str(MODEL_ROOT / "punc"), quantize=True, **opts)


def get_engine() -> FunASREngine:
    global _ENGINE
    with _LOCK:
        if _ENGINE is None:
            _ENGINE = FunASREngine()
        return _ENGINE


def warmup() -> dict:
    e = get_engine()
    return {"ok": True, "engine": "FunASR ONNX (Paraformer-large + FSMN VAD + CT-Transformer)"}


def _decode_window(src: Path, offset_s: int, length_s: int = 60) -> bytes:
    cmd = [
        str(ROOT / "runtime" / "ffmpeg.exe"), "-hide_banner", "-loglevel", "error", "-nostdin",
        "-ss", str(offset_s), "-i", str(src), "-t", str(length_s),
        "-map", "0:a:0", "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "pipe:1",
    ]
    from backend import procs
    code, raw, err = procs.run(cmd, timeout=180, text=False)
    if code != 0:
        raise RuntimeError(f"音频解码失败：{(err or b'').decode('utf-8', 'ignore')[-200:] if isinstance(err, bytes) else str(err)[-200:]}")
    return raw or b""


def _punctuate(engine, text: str) -> str:
    if not text:
        return ""
    try:
        res = engine.punc(text)
        out = res[0] if isinstance(res, (list, tuple)) else res
        if isinstance(out, dict):
            out = out.get("text", "")
        if isinstance(out, str) and out.strip():
            return out.strip()
    except Exception:
        pass
    return text.strip()


def _read_wav_samples(wav: Path):
    """读取 16kHz 单声道 WAV 为 float32 波形，严格按文件头计算时长。

    长音频整段送入 VAD（FunASR 官方 vad_bin.py 内部按 6000 帧迭代维护 FSMN 状态），
    不再用固定 60s 窗硬切，避免窗口边界漏字与尾部截断。
    """
    import wave
    import numpy as np
    with wave.open(str(wav), "rb") as wf:
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        rate = wf.getframerate()
        frames = wf.getnframes()
        raw = wf.readframes(frames)
    if sw != 2 or rate != 16000 or ch != 1:
        # 非标准 WAV：用 FFmpeg 统一转成 16k/mono/s16le
        pcm = _decode_window(wav, 0, length_s=10**9)
        return np.frombuffer(pcm, dtype=np.float32)
    samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    return samples


def _vad_intervals(engine, samples) -> list[tuple[int, int]]:
    """整段 VAD；覆盖不足时按能量补漏，保证长视频尾段不被丢弃。"""
    import numpy as np
    duration_ms = int(len(samples) / 16)
    intervals: list[tuple[int, int]] = []
    try:
        res = engine.vad(samples)
        raw = res[0] if res and isinstance(res[0], (list, tuple)) else []
        intervals = [(max(0, int(a)), min(duration_ms, int(b))) for a, b in raw if int(b) > int(a)]
    except Exception as exc:
        print(f"[funasr] 长音频 VAD 失败，改用全时段分段: {exc}", file=sys.stderr, flush=True)
    # 保护：长音频 VAD 若漏掉尾部或大片区间，用 RMS 能量检测补齐
    covered = [False] * (duration_ms // 1000 + 2)
    for a, b in intervals:
        for s in range(a // 1000, min(len(covered), b // 1000 + 1)):
            covered[s] = True
    gaps: list[tuple[int, int]] = []
    g0 = -1
    for sec, ok in enumerate(covered):
        if not ok and g0 < 0:
            g0 = sec
        elif ok and g0 >= 0:
            if sec - g0 >= 2:
                gaps.append((g0 * 1000, sec * 1000))
            g0 = -1
    if g0 >= 0 and duration_ms // 1000 - g0 >= 2:
        gaps.append((g0 * 1000, duration_ms))
    for a, b in gaps:
        # 跳过纯静音间隙，仅补齐有语音能量的部分
        chunk = samples[a * 16:min(len(samples), b * 16)]
        if len(chunk) and float(np.sqrt(np.mean(chunk * chunk))) > 0.006:
            intervals.append((a, b))
    intervals = sorted(set(intervals))
    if not intervals:
        intervals = [(0, duration_ms)]
    print(f"[funasr] 音频 {duration_ms}ms，VAD/补漏区间 {len(intervals)} 个，"
          f"末尾覆盖至 {intervals[-1][1]}ms", file=sys.stderr, flush=True)
    return intervals


def _recognize_samples(engine, samples, offset_ms: int, duration_ms: int) -> list[dict]:
    if not len(samples):
        return []
    intervals = _vad_intervals(engine, samples)
    out: list[dict] = []
    for start, end in intervals:
        start, end = max(0, int(start)), min(int(end), duration_ms)
        if end <= start:
            continue
        for begin in range(start, end, 25_000):
            finish = min(end, begin + 25_000)
            if finish - begin < 150:
                continue
            seg = samples[begin * 16:finish * 16]
            if not len(seg):
                continue
            try:
                preds = engine.asr(seg)
            except Exception as exc:
                print(f"[funasr] 识别失败({begin}-{finish}ms): {exc}", file=sys.stderr, flush=True)
                continue
            if not preds:
                continue
            raw = preds[0].get("preds", "") if isinstance(preds[0], dict) else ""
            if isinstance(raw, (tuple, list)):
                raw = raw[0] if raw else ""
            if not isinstance(raw, str) or not raw.strip():
                continue
            text = _punctuate(engine, raw)
            out.append({
                "start": round((offset_ms + begin) / 1000, 2),
                "end": round((offset_ms + finish) / 1000, 2),
                "text": text,
                "source": "asr",
            })
    return out


def transcribe(wav: Path, model: str = "funasr", on_progress=None) -> list[dict]:
    """返回带时间轴的段落列表，覆盖整段音频，供文案提取与字幕流水线复用。"""
    if on_progress:
        on_progress("加载 FunASR 本地模型…", 5)
    engine = get_engine()
    samples = _read_wav_samples(wav)
    dur_ms = int(len(samples) / 16)
    if on_progress:
        on_progress("整段语音检测（VAD）中…", 12)
    out = _recognize_samples(engine, samples, 0, dur_ms)
    if on_progress:
        on_progress("标点恢复与整理…", 98)
    return out
