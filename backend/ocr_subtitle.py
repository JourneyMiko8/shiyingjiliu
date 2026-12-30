"""画面硬字幕 OCR：只识别底部字幕带，剔除标题、贴纸、水印、弹幕与界面文字。

所有判断都基于字幕的排版特征（居中、底带、单行高度、置信度）与文本特征，
目的不是「尽量多识别」，而是「宁缺毋滥」，避免字幕文件混入乱码与无用字。
"""
from __future__ import annotations

import re
from collections import Counter
from difflib import SequenceMatcher

# 平台界面 / 互动引导 / 水印常见词（整行或近似整行命中时剔除）
_UI_WORDS = (
    "关注", "点赞", "评论", "收藏", "转发", "分享", "私信", "主页", "点击进入",
    "立即观看", "点击链接", "上下滑动", "展开", "收起", "更多", "举报", "不感兴趣",
    "广告", "推广", "赞助", "商务合作", "创作中心", "抖音号", "快手号", "小红书号",
    "视频号", "原创", "热门", "推荐", "猜你喜欢", "播放", "倍速", "高清", "超清",
    "前往", "下载APP", "打开APP", "复制链接", "已关注", "订阅", "扫码", "长按",
    "微信", "公众号", "小程序", "VIP", "会员", "登录", "注册", "立即购买",
)
_CJK = re.compile(r"[\u4e00-\u9fff]")
_PUNCT = re.compile(r"[\s\W_]+", re.UNICODE)
_REPEAT = re.compile(r"(.)\1{3,}")


def _clean(text: str) -> str:
    s = str(text or "").replace("\u3000", " ").strip()
    s = re.sub(r"\s+", " ", s)
    return s.strip(" |·/\\-_[]()【】「」《》")


def _is_noise(text: str) -> bool:
    if len(text) < 2 or _PUNCT.sub("", text) == "":
        return True
    if _REPEAT.search(text):
        return True
    for w in _UI_WORDS:
        if w in text and len(text) <= len(w) + 5:
            return True
    # 纯 ASCII 且无空格的长串多为水印/域名/乱码
    if not _CJK.search(text) and re.fullmatch(r"[A-Za-z0-9_\-+./:;|]+", text) and len(text) >= 8:
        return True
    # 连续全大写词组（品牌 LOGO / 拼音水印识别成 XING HUA、CING HOA 之类）
    if re.search(r"[A-Z]{2,}(?:\s+[A-Z]{2,})+", text):
        return True
    # 中文为主却夹带大量无意义拉丁字母
    if _CJK.search(text):
        letters = len(re.findall(r"[A-Za-z]", text))
        if letters >= 3 and letters / max(1, len(text)) > 0.28:
            return True
    return False


def subtitle_lines(ocr, im, min_score: float = 0.75) -> list[str]:
    """从一帧图像中只抽取「字幕行」，返回已去重、按位置排序的文本行。"""
    h, w = im.shape[:2]
    y0, y1 = int(h * 0.66), int(h * 0.96)
    crop = im[y0:y1, :]
    res, _ = ocr(crop)
    if not res:
        return []

    kept: list[tuple[float, float, str]] = []
    for box, txt, score in res:
        try:
            if float(score) < min_score:
                continue
            pts = [(float(p[0]), float(p[1])) for p in box]
        except Exception:
            continue
        if len(pts) < 4:
            continue
        xs = [p[0] for p in pts]
        ys = [p[1] + y0 for p in pts]
        bx0, bx1 = min(xs), max(xs)
        by0, by1 = min(ys), max(ys)
        bw, bh = bx1 - bx0, by1 - by0
        xc = (bx0 + bx1) / (2 * w)
        yc = (by0 + by1) / (2 * h)
        # 字幕通常位于画面下方居中区域，高度不超过画面 13%
        if not (0.70 <= yc <= 0.93):
            continue
        if not (0.018 <= bh / h <= 0.13):
            continue
        if not (0.06 <= bw / w <= 0.92):
            continue
        if abs(xc - 0.5) > 0.36:
            continue
        line = _clean(txt)
        if _is_noise(line):
            continue
        kept.append((by0, bx0, line))

    if not kept:
        return []
    kept.sort(key=lambda x: (round(x[0] / max(1, h * 0.02)), x[1]))
    out: list[str] = []
    for _, _, line in kept:
        # 同一帧内重叠识别出的近似重复行只保留一次
        if any(SequenceMatcher(None, line, prev).ratio() >= 0.88 for prev in out):
            continue
        out.append(line)
    return out


def _similar(a: str, b: str) -> bool:
    if a == b:
        return True
    if abs(len(a) - len(b)) > max(3, int(max(len(a), len(b)) * 0.35)):
        return False
    return SequenceMatcher(None, a, b).ratio() >= 0.84


def merge_frames(raw: list[tuple[float, str]], step: float = 0.8) -> list[dict]:
    """合并连续帧中相同或高度相似的字幕，用多数投票消除逐帧 OCR 抖动错字。"""
    merged: list[dict] = []
    for t, txt in raw:
        text = txt.strip()
        if not text:
            continue
        if merged and _similar(merged[-1]["_variants"][-1], text) and t - merged[-1]["end"] <= step * 1.6:
            g = merged[-1]
            g["_variants"].append(text)
            g["end"] = round(t + step, 2)
            counts = Counter(g["_variants"])
            g["text"] = sorted(counts.items(), key=lambda kv: (kv[1], len(kv[0])), reverse=True)[0][0]
        else:
            merged.append({"start": t, "end": round(t + step, 2), "text": text,
                           "source": "ocr", "_variants": [text]})
    out = []
    for i, g in enumerate(merged):
        dur = g["end"] - g["start"]
        # 单帧闪现的极短噪点直接丢弃
        if dur < step * 1.2 and len(g["text"]) <= 2 and len(merged) > 4:
            continue
        g.pop("_variants", None)
        out.append(g)
    return out
