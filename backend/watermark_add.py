"""拾影·集流 —— 视频/图片加水印（独立复刻非丨剪「水印」能力）。

支持文字水印与图片水印、九宫格位置、透明度、缩放、旋转、平铺密度、定时显隐。
用 Pillow 预渲染透明 PNG 后交给 FFmpeg overlay，规避 drawtext 中文字体与转义问题。
"""
from __future__ import annotations

import math
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
FFMPEG = ROOT / "runtime" / "ffmpeg.exe"
FFPROBE = ROOT / "runtime" / "ffprobe.exe"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
FONT_CANDIDATES = [
    Path("C:/Windows/Fonts/msyhbd.ttc"),
    Path("C:/Windows/Fonts/msyh.ttc"),
    Path("C:/Windows/Fonts/simhei.ttf"),
]

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}


def _run(cmd: list[str], timeout: int = 7200) -> tuple[int, str, str]:
    p = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="ignore",
                       timeout=timeout, creationflags=CREATE_NO_WINDOW)
    return p.returncode, p.stdout or "", p.stderr or ""


def probe(video: Path) -> dict:
    p = subprocess.run([str(FFPROBE), "-v", "error", "-show_entries",
                        "stream=index,codec_type,width,height:format=duration",
                        "-of", "json", str(video)],
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60, creationflags=CREATE_NO_WINDOW)
    try:
        import json
        d = json.loads(p.stdout or "{}")
        vs = next((s for s in d.get("streams", []) if s.get("codec_type") == "video"), {})
        return {"width": int(vs.get("width") or 1080), "height": int(vs.get("height") or 1920),
                "hasAudio": any(s.get("codec_type") == "audio" for s in d.get("streams", [])),
                "duration": float((d.get("format") or {}).get("duration") or 0)}
    except Exception:
        return {"width": 1080, "height": 1920, "hasAudio": False, "duration": 0}


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    if bold:
        for f in FONT_CANDIDATES:
            if f.is_file():
                try:
                    return ImageFont.truetype(str(f), size)
                except Exception:
                    pass
    for f in [FONT_CANDIDATES[1], FONT_CANDIDATES[0], FONT_CANDIDATES[2]]:
        if f.is_file():
            try:
                return ImageFont.truetype(str(f), size)
            except Exception:
                pass
    return ImageFont.load_default()


def _parse_color(val: str, default: str = "#FFFFFF") -> tuple[int, int, int]:
    s = str(val or default).strip().lstrip("#")
    if len(s) == 6 and re.fullmatch(r"[0-9a-fA-F]{6}", s):
        return tuple(int(s[i:i + 2], 16) for i in (0, 2, 4))
    return (255, 255, 255)


def _single_layer(params: dict, base_w: int, base_h: int) -> Image.Image:
    """把文字或图片水印渲染成单块透明 RGBA 图像。"""
    mode = str(params.get("mode") or "text")
    opacity = max(0.05, min(1.0, float(params.get("opacity", 0.45))))
    scale = max(0.3, min(3.0, float(params.get("scale", 1.0))))
    angle = max(-45.0, min(45.0, float(params.get("angle", -18))))
    if mode == "image":
        img = Path(str(params.get("image") or "").strip().strip('"'))
        if not img.is_file():
            raise FileNotFoundError("水印图片不存在")
        layer = Image.open(img).convert("RGBA")
        iw, ih = layer.size
        limit = min(base_w, base_h) * (0.45 if params.get("tiled") else 0.65)
        k = min(1.0, limit / max(iw, ih, 1)) * scale
        layer = layer.resize((max(8, int(iw * k)), max(8, int(ih * k))), Image.Resampling.LANCZOS)
    else:
        text = str(params.get("text") or "@拾影集流").strip()
        if not text:
            raise ValueError("请输入水印文字")
        size = max(12, min(240, int(params.get("fontSize") or max(20, round(min(base_w, base_h) * 0.045)))))
        font = _font(size, bool(params.get("bold", True)))
        color = _parse_color(params.get("color"))
        probe_img = Image.new("RGBA", (4, 4))
        d0 = ImageDraw.Draw(probe_img)
        box = d0.multiline_textbbox((0, 0), text, font=font, spacing=6)
        tw, th = max(8, box[2] - box[0] + 16), max(8, box[3] - box[1] + 16)
        layer = Image.new("RGBA", (tw + 20, th + 20), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        stroke = 1 if params.get("bold", True) else 0
        d.multiline_text((10 - box[0], 10 - box[1]), text, font=font, fill=color + (255,),
                         spacing=6, stroke_width=stroke, stroke_fill=(0, 0, 0, 130))
        k = scale
        if k != 1.0:
            layer = layer.resize((max(8, int(layer.width * k)), max(8, int(layer.height * k))),
                                 Image.Resampling.LANCZOS)
    if angle:
        layer = layer.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC)
    alpha = layer.getchannel("A").point(lambda a: int(a * opacity))
    layer.putalpha(alpha)
    return layer


def build_overlay_png(params: dict, width: int, height: int, out: Path) -> tuple[str, str]:
    """生成整块水印覆盖图，返回 (x, y) FFmpeg overlay 坐标表达式。"""
    layer = _single_layer(params, width, height)
    margin = max(8, int(params.get("margin") or round(min(width, height) * 0.04)))
    tiled = bool(params.get("tiled"))
    if tiled:
        density = str(params.get("density") or "normal")
        gap_ratio = {"sparse": 0.75, "normal": 0.35, "dense": 0.12}.get(density, 0.35)
        gap = max(12, int(min(layer.width, layer.height) * gap_ratio))
        canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        for y in range(-layer.height, height + layer.height, layer.height + gap):
            for x in range(-layer.width, width + layer.width, layer.width + gap):
                canvas.alpha_composite(layer, (x, y))
        canvas.save(out)
        return "0", "0"
    placement = str(params.get("placement") or "bottom_right")
    col = {"left": 0, "center": 1, "right": 2}[placement.split("_")[0]]
    row = {"top": 0, "middle": 1, "bottom": 2}[placement.split("_")[1]]
    xs = [str(margin), "(W-w)/2", f"W-w-{margin}"]
    ys = [str(margin), "(H-h)/2", f"H-h-{margin}"]
    layer.save(out)
    return xs[col], ys[row]


def apply(src: Path, params: dict, out: Path) -> Path:
    """给单个视频或图片加水印，原文件不动。"""
    info = probe(src)
    w, h = info["width"], info["height"]
    tmp = Path(tempfile.mkdtemp(prefix="sy_wm_"))
    try:
        overlay = tmp / "wm.png"
        x, y = build_overlay_png(params, w, h, overlay)
        oa = str(overlay).replace("\\", "/").replace(":", r"\:")
        ov = f"overlay=x='{x}':y='{y}':format=auto"
        show = int(params.get("showSeconds") or 0)
        hide = int(params.get("hideSeconds") or 0)
        if show > 0:
            ov += f":enable='lt(mod(t,{show + hide}),{show})'"
        is_img = src.suffix.lower() in IMAGE_EXTS
        if is_img:
            out = out.with_suffix(".png")
            cmd = [str(FFMPEG), "-y", "-hide_banner", "-loglevel", "error",
                   "-i", str(src), "-i", str(overlay), "-filter_complex",
                   f"[0:v][1:v]{ov}[v]", "-map", "[v]", "-frames:v", "1", str(out)]
        else:
            cmd = [str(FFMPEG), "-y", "-hide_banner", "-loglevel", "error",
                   "-i", str(src), "-i", str(overlay), "-filter_complex",
                   f"[0:v][1:v]{ov}[v]", "-map", "[v]"]
            if info["hasAudio"]:
                cmd += ["-map", "0:a:0?"]
            cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                    "-pix_fmt", "yuv420p", "-c:a", "copy" if info["hasAudio"] else "aac",
                    "-movflags", "+faststart", str(out)]
        code, _, err = _run(cmd)
        if code != 0 or not out.is_file() or out.stat().st_size == 0:
            raise RuntimeError(f"加水印失败：{(err or '')[-400:]}")
        return out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
