"""拾影 · 集流 图标生成（原设计 · 高清重制版）

设计完全沿用原版「蓝渐变圆角底板 + 白色胶片框」：
  - 圆角底板：圆角比例 0.325，150° 蓝色渐变 rgb(96,146,255) → rgb(42,83,214)
  - 顶部内高光：约 0.4% 内缩的白色半透明描边
  - 白色胶片：24x24 viewBox，描边 1.8 单位，外框 (3,3.5)-(21,20.5)，圆角 2.2 单位，
    左右竖轨 x=7 / x=17，横档 y=8.5 / y=15.5

为了让任务栏小尺寸也「一模一样且清晰」，16~64px 不再由大图缩小糊掉，
而是按同一比例做像素级对齐绘制（描边落在整数像素、齿孔间隙 ≥1px）：
  每条列 = 描边 t + 齿孔 g + 竖轨 rail；竖向 = 描边 t + 三段齿孔 + 两道横档 cb + 描边 t

输出：public/icons/*.png + shiying.ico、build/assets/shiying.(ico|png)、public/favicons.db
"""
from __future__ import annotations

import io
import shutil
import sqlite3
import struct
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "build" / "assets"
PUBLIC = ROOT / "public" / "icons"
PUBLIC.mkdir(parents=True, exist_ok=True)
ASSETS.mkdir(parents=True, exist_ok=True)
PREVIEW_DIR = ROOT / ".build"

WHITE = (255, 255, 255, 255)
BLUE_TOP = np.array([96, 146, 255], dtype=np.float32)
BLUE_BOTTOM = np.array([42, 83, 214], dtype=np.float32)

# 小尺寸像素对齐参数：n -> (t 描边, g 齿孔间隙, rail 竖轨宽, cb 横档厚, iw 内窗宽, ih 内窗高)
SMALL_TABLE = {
    16: (1, 1, 1, 1, 4, 5),
    20: (1, 1, 1, 1, 6, 7),
    24: (2, 1, 1, 1, 6, 6),
    28: (2, 1, 1, 1, 9, 8),
    32: (2, 1, 1, 1, 9, 10),
    36: (3, 1, 2, 1, 10, 9),
    40: (3, 1, 2, 1, 12, 11),
    48: (2, 2, 2, 2, 10, 16),
    56: (3, 2, 2, 2, 11, 18),
    64: (3, 2, 3, 3, 12, 21),
}


def _gradient(size: int) -> Image.Image:
    """150° 斜向渐变（与原脚本公式一致）。"""
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    dx, dy = 0.5, 0.8660254
    t = np.clip((xx * dx + yy * dy) / (size * (dx + dy)), 0.0, 1.0)
    rgb = BLUE_TOP[None, None, :] * (1 - t[..., None]) + BLUE_BOTTOM[None, None, :] * t[..., None]
    return Image.fromarray(rgb.clip(0, 255).astype(np.uint8), "RGB").convert("RGBA")


def _plate(size: int) -> Image.Image:
    """圆角渐变底板（满幅、比例 0.325 圆角）。"""
    grad = _gradient(size)
    radius = max(1, int(round(size * 0.325)))
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, size - 1, size - 1], radius=radius, fill=255)
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    img.paste(grad, (0, 0), mask)
    return img


def build_fine_master(stroke_units: float = 1.8, inset: float = 3.0, size: int = 2048) -> Image.Image:
    """原版矢量精度母版（96px 及以上全部由它 LANCZOS 采样）。"""
    S = size
    img = _plate(S)
    d = ImageDraw.Draw(img)
    radius = int(S * 0.325)
    # 顶部内高光（inset 0 1px 0 rgba(255,255,255,0.55)）
    d.rounded_rectangle([8, 8, S - 9, S - 9], radius=radius - 4,
                        outline=(255, 255, 255, 130), width=max(2, int(S * 0.003)))

    # 24x24 胶片图标居中于 40x40 底板：每边 8/40=0.2，单位长度 0.025*S
    u = S * 0.025
    ox = oy = S * 0.2

    def P(x: float, y: float) -> tuple[float, float]:
        return (ox + x * u, oy + y * u)

    lw = max(2, int(round(stroke_units * u)))
    x0, x1 = inset, 24 - inset
    d.rounded_rectangle([P(x0, 3.5), P(x1, 20.5)], radius=int(round(2.2 * u)), outline=WHITE, width=lw)
    bar_l, bar_r = x0 + 4.0, x1 - 4.0
    for a, b in [((bar_l, 3.5), (bar_l, 20.5)), ((bar_r, 3.5), (bar_r, 20.5)),
                 ((x0, 8.5), (bar_l, 8.5)), ((x0, 15.5), (bar_l, 15.5)),
                 ((bar_r, 8.5), (x1, 8.5)), ((bar_r, 15.5), (x1, 15.5))]:
        d.line([P(*a), P(*b)], fill=WHITE, width=lw)
    return img


def build_snapped(n: int, params: tuple[int, int, int, int, int, int], ss: int = 16) -> Image.Image:
    """像素对齐小图：描边/齿孔/竖轨/横档全部落在整数像素网格上。"""
    t, g, rail, cb, iw, ih = params
    fw = 2 * (t + g + rail) + iw
    fh = 2 * t + ih
    x0 = (n - fw) // 2
    y0 = (n - fh) // 2

    S = n * ss
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    grad = _gradient(S)
    radius = max(1, int(round(n * 0.325))) * ss
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, S - 1, S - 1], radius=radius, fill=255)
    img.paste(grad, (0, 0), mask)

    d = ImageDraw.Draw(img)
    r_out = max(1, int(round(n * 0.055)))

    def rect(x: int, y: int, w: int, h: int) -> None:
        d.rectangle([x * ss, y * ss, (x + w) * ss - 1, (y + h) * ss - 1], fill=WHITE)

    # 外框（圆角描边）
    d.rounded_rectangle([x0 * ss, y0 * ss, (x0 + fw) * ss - 1, (y0 + fh) * ss - 1],
                        radius=r_out * ss, outline=WHITE, width=t * ss)
    # 左右竖轨
    rail_l = x0 + t + g
    rail_r = x0 + fw - t - g - rail
    rect(rail_l, y0 + t, rail, ih)
    rect(rail_r, y0 + t, rail, ih)

    # 竖向三段齿孔 + 两道横档（横档落在齿孔列位置，把齿孔切成三段）
    remain = ih - 2 * cb
    s1 = max(1, remain // 3)
    s2 = remain - 2 * s1
    for yy in (y0 + t + s1, y0 + t + s1 + cb + s2):
        rect(x0 + t, yy, g + rail, cb)
        rect(rail_r, yy, rail + g, cb)
    return img.resize((n, n), Image.LANCZOS)


_small_cache: Image.Image | None = None


def small_master() -> Image.Image:
    """原版「加粗小图」母版：用于 64px 未被 SMALL_TABLE 覆盖的过渡尺寸。"""
    global _small_cache
    if _small_cache is None:
        _small_cache = build_fine_master(stroke_units=3.0, inset=2.4)
    return _small_cache


def render(n: int, fine: Image.Image) -> Image.Image:
    if n in SMALL_TABLE:
        return build_snapped(n, SMALL_TABLE[n])
    if n < 96:
        return small_master().resize((n, n), Image.LANCZOS)
    return fine.resize((n, n), Image.LANCZOS)


ICO_SIZES = [16, 20, 24, 28, 32, 36, 40, 48, 56, 64, 96, 128, 192, 256]
PNG_SIZES = [16, 20, 24, 32, 40, 48, 64, 96, 128, 192, 256, 512]
FAV_DB_SIZES = [16, 20, 24, 32, 48, 64, 128]


def write_ico(path: Path, fine: Image.Image, sizes: list[int]) -> None:
    entries = []
    for n in sizes:
        buf = io.BytesIO()
        render(n, fine).save(buf, format="PNG", optimize=True)
        entries.append((n, buf.getvalue()))
    with open(path, "wb") as f:
        f.write(struct.pack("<HHH", 0, 1, len(entries)))
        off = 6 + 16 * len(entries)
        for n, blob in entries:
            f.write(struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(blob), off))
            off += len(blob)
        for _, blob in entries:
            f.write(blob)


def write_favicons_db(db: Path, fine: Image.Image) -> None:
    if db.exists():
        db.unlink()
    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE meta(key LONGVARCHAR NOT NULL UNIQUE PRIMARY KEY, value LONGVARCHAR)")
    con.execute("CREATE TABLE icon_mapping(id INTEGER PRIMARY KEY,page_url LONGVARCHAR NOT NULL,"
                "icon_id INTEGER,page_url_type INTEGER DEFAULT 0)")
    con.execute("CREATE TABLE favicons(id INTEGER PRIMARY KEY,url LONGVARCHAR NOT NULL,icon_type INTEGER DEFAULT 1)")
    con.execute("CREATE TABLE favicon_bitmaps(id INTEGER PRIMARY KEY,icon_id INTEGER NOT NULL,"
                "last_updated INTEGER DEFAULT 0,image_data BLOB,width INTEGER DEFAULT 0,height INTEGER DEFAULT 0,"
                "last_requested INTEGER DEFAULT 0)")
    con.execute("INSERT INTO meta VALUES ('version','9')")
    con.execute("INSERT INTO meta VALUES ('last_compatible_version','9')")
    now = int((time.time() + 11644473600) * 1_000_000)
    con.execute("INSERT INTO favicons VALUES (1, ?, 1)", ("http://127.0.0.1:8891/icons/shiying.ico",))
    for n in FAV_DB_SIZES:
        buf = io.BytesIO()
        render(n, fine).save(buf, format="PNG", optimize=True)
        con.execute("INSERT INTO favicon_bitmaps(icon_id,last_updated,image_data,width,height,last_requested) "
                    "VALUES (1,?,?,?,?,?)", (now, buf.getvalue(), n, n, now))
    con.execute("INSERT INTO icon_mapping(page_url,icon_id,page_url_type) VALUES ('http://127.0.0.1:8891/',1,0)")
    con.execute("INSERT INTO icon_mapping(page_url,icon_id,page_url_type) VALUES ('http://127.0.0.1:8891',1,0)")
    con.commit()
    con.close()


def preview_sheet(fine: Image.Image, out: Path) -> None:
    sheet = Image.new("RGBA", (900, 400), (243, 243, 243, 255))
    d = ImageDraw.Draw(sheet)
    x = 20
    for n in (16, 20, 24, 32, 40, 48, 64, 128):
        im = render(n, fine)
        sheet.alpha_composite(im, (x, 24 + (128 - n)))
        d.text((x, 160), f"{n}px", fill=(60, 60, 60, 255))
        x += max(n, 44) + 20
    # 第二行：16 / 24 / 32 / 48 放大 4 倍（NEAREST）检查像素清晰度
    xx = 20
    for n in (16, 24, 32, 48):
        im = render(n, fine)
        big = im.resize((n * 4, n * 4), Image.NEAREST)
        sheet.alpha_composite(big, (xx, 190))
        xx += n * 4 + 24
    sheet.save(out)


def main() -> None:
    fine = build_fine_master()
    ico = ASSETS / "shiying.ico"
    write_ico(ico, fine, ICO_SIZES)
    shutil.copyfile(ico, PUBLIC / "shiying.ico")
    for n in PNG_SIZES:
        render(n, fine).save(PUBLIC / f"shiying-{n}.png", format="PNG", optimize=True)
    render(16, fine).save(PUBLIC / "favicon-16.png", format="PNG", optimize=True)
    render(32, fine).save(PUBLIC / "favicon-32.png", format="PNG", optimize=True)
    fine.resize((512, 512), Image.LANCZOS).save(ASSETS / "shiying.png", format="PNG", optimize=True)
    write_favicons_db(ROOT / "public" / "favicons.db", fine)
    PREVIEW_DIR.mkdir(exist_ok=True)
    preview_sheet(fine, PREVIEW_DIR / "icon_preview.png")
    print("icon ->", ico, ico.stat().st_size, "bytes; frames", len(ICO_SIZES))
    print("preview ->", PREVIEW_DIR / "icon_preview.png")


if __name__ == "__main__":
    main()
