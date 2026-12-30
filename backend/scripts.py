"""文案整理 · 自动行业分类 · 结构拆解与深度二次创作（通用行业，不预设业务场景）。

离线段落：
  - 中文 n-gram + TF 关键词提炼（无外部模型 / 无第三方依赖）
  - 通用行业词库 + 用户自定义分类关键词 → 自动归纳行业分类并动态新建类目
  - 口播结构角色识别（钩子 / 痛点 / 方法 / 案例 / 证据 / 观点 / CTA）
  - 8 套叙事框架（PAS / AIDA / SCQA / 问题解决 / 故事反差 / 清单干货 /
    对比测评 / 观点评论）× 视角 × 语气 × 时长 × 原创强度 的离线重构
在线增强：若用户已在设置中配置 OpenAI 兼容接口，则把完整结构化参数送入模型精改。
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "scripts"
DATA.mkdir(parents=True, exist_ok=True)
ITEM_FILE = DATA / "items.json"
CAT_FILE = DATA / "categories.json"
CAT_KW_FILE = DATA / "category_keywords.json"
EXPORT_DIR = DATA / "exports"
UNCLASSIFIED = "未分类"
_LOCK = threading.RLock()

# 通用行业词库（面向所有内容创作者，不绑定任何单一业务）
INDUSTRY_HINTS: dict[str, list[str]] = {
    "美食餐饮": ["餐饮", "饭店", "菜品", "食材", "厨房", "烘焙", "咖啡", "奶茶", "火锅", "烧烤", "菜谱", "小吃", "面食", "探店", "味道"],
    "酒水茶饮": ["白酒", "红酒", "啤酒", "茶叶", "茶饮", "清香", "酱香", "纯粮", "精酿", "调酒", "酒厂", "口感", "原浆"],
    "美妆护肤": ["护肤", "美妆", "化妆品", "口红", "面膜", "防晒", "彩妆", "肤质", "抗老", "精华", "卸妆"],
    "服饰穿搭": ["穿搭", "衣服", "外套", "裙子", "鞋子", "搭配", "显瘦", "面料", "版型", "牛仔", "西装"],
    "数码科技": ["手机", "电脑", "耳机", "相机", "芯片", "数码", "平板", "键盘", "显卡", "智能手表", "系统"],
    "AI与效率工具": ["AI", "人工智能", "大模型", "提示词", "自动化", "效率", "智能体", "工具", "工作流", "生成", "算力"],
    "家居收纳": ["家居", "收纳", "装修", "客厅", "卧室", "家具", "软装", "清洁", "整理", "厨房收纳"],
    "母婴育儿": ["宝宝", "育儿", "母婴", "辅食", "早教", "亲子", "奶粉", "带娃", "幼儿园"],
    "健康养生": ["养生", "健康", "中医", "睡眠", "饮食", "营养", "体态", "作息", "养生茶"],
    "健身运动": ["健身", "跑步", "减脂", "增肌", "瑜伽", "训练", "马拉松", "跳绳", "拉伸"],
    "旅游出行": ["旅游", "旅行", "攻略", "酒店", "机票", "露营", "自驾", "景点", "民宿", "出行"],
    "汽车交通": ["汽车", "新车", "电车", "续航", "驾照", "车险", "改装", "机油", "SUV", "充电"],
    "教育培训": ["考试", "考研", "学习", "课程", "培训", "老师", "学生", "刷题", "考证", "知识点"],
    "职场成长": ["职场", "面试", "简历", "跳槽", "升职", "沟通", "管理", "工作", "团队", "能力"],
    "财经投资": ["股票", "基金", "A股", "港股", "投资", "理财", "财报", "估值", "收益", "市场"],
    "财税法务": ["税务", "记账", "报税", "注册公司", "发票", "合同", "社保", "法律", "合规", "工商"],
    "房产装修": ["买房", "房贷", "租房", "楼盘", "户型", "物业", "公积金", "验房", "家装"],
    "宠物": ["猫", "狗", "宠物", "铲屎官", "猫粮", "狗粮", "养猫", "养狗", "宠物店"],
    "游戏娱乐": ["游戏", "手游", "主机", "电竞", "副本", "角色", "装备", "Steam", "剧情"],
    "摄影剪辑": ["拍摄", "剪辑", "运镜", "镜头", "调色", "字幕", "分镜", "短视频", "转场", "配音"],
    "电商经营": ["直播", "带货", "选品", "店铺", "客单价", "转化率", "货架", "退货", "供应链", "运营"],
    "本地生活": ["同城", "本地", "门店", "优惠", "团购", "外卖", "到家", "商圈", "服务"],
    "情感心理": ["情感", "恋爱", "婚姻", "情绪", "焦虑", "心理", "关系", "内耗"],
    "科普知识": ["科学", "历史", "地理", "原理", "实验", "冷知识", "考古", "天文", "生物"],
}

STOPWORDS = set("""
的 了 是 在 我 你 他 她 它 们 这 那 个 一 二 三 第 有 和 就 都 而 及 与 或 但 也 很 太 更
把 被 让 给 从 到 对 为 以 于 之 其 中 上 下 里 外 前 后 时 候 说 做 看 想 要 会 能 可以
什么 怎么 如何 为什么 是不是 有没有 这个 那个 这些 那些 一个 一些 一下 一点 因为 所以 但是
总是 第一步 第二步 第三步
如果 然后 而且 虽然 已经 还是 不是 没有 很多 非常 真的 其实 知道 看看 觉得 大家 现在 自己
我们 你们 他们 朋友 视频 内容 东西 地方 事情 问题 方式 时候 之后 之前 需要 应该 可能 一定
点赞 关注 收藏 评论 分享 转发 私信 主页 链接 屏幕 下方 上方 今天 昨天 明天 开始 结束 最后
""".split())

# 结构角色识别（通用口播语言标记，不绑定行业话术）
ROLE_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("开场钩子", ("为什么", "是不是", "还在", "别再", "有没有", "你知道", "先别", "很多人", "你以为", "先问一句")),
    ("痛点提问", ("难", "累", "踩坑", "亏", "焦虑", "麻烦", "困扰", "浪费", "后悔", "怎么办", "不放心", "发愁")),
    ("方法干货", ("方法", "步骤", "技巧", "第一", "第二", "第三", "怎么选", "如何做", "建议", "清单", "记住", "关键是")),
    ("案例故事", ("我", "朋友", "客户", "有一次", "亲身", "当时", "后来", "之前", "那天", "举个例子")),
    ("数据证据", ("%", "倍", "年", "天", "元", "万", "实测", "数据", "对比", "检测", "统计")),
    ("观点判断", ("其实", "我认为", "真相", "本质", "核心", "不是", "而是", "结论", "意味着")),
    ("行动引导", ("关注", "收藏", "评论", "私信", "试试", "留言", "主页", "链接", "下单", "领取")),
]

FRAMEWORKS: dict[str, dict] = {
    "PAS": {"label": "痛点 · 放大 · 方案（PAS）", "slots": ["开场钩子", "痛点提问", "方法干货"]},
    "AIDA": {"label": "注意 · 兴趣 · 欲望 · 行动（AIDA）", "slots": ["开场钩子", "案例故事", "数据证据", "行动引导"]},
    "SCQA": {"label": "情境 · 冲突 · 问题 · 答案（SCQA）", "slots": ["案例故事", "痛点提问", "开场钩子", "方法干货"]},
    "问题解决": {"label": "现象 · 原因 · 方法 · 结果", "slots": ["案例故事", "观点判断", "方法干货", "数据证据"]},
    "故事反差": {"label": "铺垫 · 转折 · 真相 · 启示", "slots": ["案例故事", "痛点提问", "观点判断", "方法干货"]},
    "清单干货": {"label": "结论 · 要点 · 案例 · 总结", "slots": ["观点判断", "方法干货", "案例故事", "数据证据"]},
    "对比测评": {"label": "维度 · 对比 · 结论 · 建议", "slots": ["数据证据", "痛点提问", "观点判断", "方法干货"]},
    "观点评论": {"label": "立场 · 论据 · 反方 · 结论", "slots": ["观点判断", "数据证据", "痛点提问", "方法干货"]},
}

TRANSITIONS = {
    "natural": ["说白了，", "再看一个更实在的点：", "这里有个关键：", "所以换个角度想，"],
    "professional": ["从实际情况看，", "进一步拆解，", "需要注意的关键在于，", "综合来看，"],
    "sharp": ["问题就出在这儿：", "别绕弯子，", "真正要紧的是：", "直接说结论："],
    "warm": ["慢慢来，先聊一个常见情况：", "其实很多人卡在这一步：", "别急，我们一步步看：", "说到这儿，"],
}

PERSONA_LABELS = {"first": "第一人称亲历", "third": "第三人称叙述", "neutral": "客观解说"}
TONE_LABELS = {"natural": "自然口语", "professional": "克制专业", "sharp": "犀利直给", "warm": "温和共情"}
CREATIVITY_LABELS = {1: "保守微调", 2: "中度重构", 3: "深度改写"}


def _read(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else default
    except Exception:
        return default


def _write(path: Path, obj):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass


def _items() -> list[dict]:
    return _read(ITEM_FILE, [])


def _categories() -> list[str]:
    cats = _read(CAT_FILE, [])
    out = [c for c in cats if isinstance(c, str) and c and c != UNCLASSIFIED] if isinstance(cats, list) else []
    for c in INDUSTRY_HINTS:
        if c not in out:
            out.append(c)
    out.append(UNCLASSIFIED)
    return out


def _cat_keywords() -> dict[str, list[str]]:
    raw = _read(CAT_KW_FILE, {})
    if isinstance(raw, dict):
        return {k: [w.strip() for w in v if str(w).strip()] for k, v in raw.items() if isinstance(v, list)}
    return {}


def _split_sentences(text: str) -> list[str]:
    raw = re.split(r"[\n\r。！？!?；;]+", str(text or ""))
    out, seen = [], set()
    for s in raw:
        s = re.sub(r"\s+", " ", s).strip(" -·•.,，:：\"'")
        if len(s) >= 4 and s not in seen:
            seen.add(s)
            out.append(s)
    return out


_STOP_CHARS = set("".join(w for w in STOPWORDS if len(w) == 1))
_STOP_PHRASES = [w for w in STOPWORDS if len(w) >= 2]


def _keywords(text: str, top: int = 8) -> list[tuple[str, float]]:
    """中文 2-4 gram + 英文数字 token 的 TF 加权提炼，零依赖离线可用。"""
    t = str(text or "").lower()
    scores: dict[str, float] = {}
    for chunk in re.findall(r"[\u4e00-\u9fff]+", t):
        # 先把停用字词作为切分边界，避免产生「么手冲咖」这类跨词碎片
        seg = chunk
        for p in sorted(_STOP_PHRASES, key=len, reverse=True):
            seg = seg.replace(p, "|")
        seg = "".join("|" if ch in _STOP_CHARS else ch for ch in seg)
        for clean in seg.split("|"):
            for n in (2, 3, 4):
                for i in range(len(clean) - n + 1):
                    w = clean[i:i + n]
                    scores[w] = scores.get(w, 0.0) + (1.0 + 0.22 * (n - 2))
    for w in re.findall(r"[a-z0-9][a-z0-9\-\.]{1,18}", t):
        if w not in STOPWORDS and not w.isdigit():
            scores[w] = scores.get(w, 0.0) + 1.3
    # 若长串包含高频短串，降低被包含的短串权重，保留更完整的词组
    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], -len(kv[0])))
    kept: list[tuple[str, float]] = []
    for w, sc in ranked:
        if any(w != k and w in k and scores.get(k, 0) >= sc for k, _ in kept[:20]):
            continue
        kept.append((w, sc))
        if len(kept) >= top * 3:
            break
    return kept[:top]


def _role_of(sentence: str) -> str:
    s = str(sentence or "")
    best, hits = "正文陈述", 0
    for role, words in ROLE_RULES:
        n = sum(s.count(w) for w in words)
        if n > hits:
            best, hits = role, n
    return best


def analyze_text(text: str, title: str = "") -> dict:
    """结构化拆解：关键词、结构角色分布、句段大纲与预计口播时长。"""
    sents = _split_sentences(text)
    kws = _keywords(f"{title} {text}", top=10)
    roles = [_role_of(s) for s in sents]
    counts: dict[str, int] = {}
    for r in roles:
        counts[r] = counts.get(r, 0) + 1
    outline = [{"role": r, "text": s[:120]} for s, r in zip(sents, roles)]
    chars = len(re.sub(r"\s+", "", str(text or "")))
    return {
        "ok": True,
        "keywords": [k for k, _ in kws],
        "roleCounts": counts,
        "outline": outline[:40],
        "sentenceCount": len(sents),
        "charCount": chars,
        "estimatedSeconds": round(chars / 4.0),
    }


def _auto_category(text: str, title: str = "") -> tuple[str, list[str], str]:
    """按内容自动归纳行业分类；匹配不到时使用提炼出的核心主题新建分类。"""
    t = f"{title} {text}"
    kws = _keywords(t, top=10)
    kw_names = [w for w, _ in kws]
    custom = _cat_keywords()
    scores: dict[str, float] = {}
    for cat, words in custom.items():
        sc = sum(2.4 for w in words if w and w.lower() in t.lower())
        if sc:
            scores[cat] = scores.get(cat, 0.0) + sc
    for cat, words in INDUSTRY_HINTS.items():
        sc = sum(1.6 * min(3, t.lower().count(w.lower())) for w in words)
        if sc:
            scores[cat] = scores.get(cat, 0.0) + sc
    if scores:
        best = max(scores, key=scores.get)
        if scores[best] >= 1.5:
            return best, kw_names[:6], _role_of(text[:80])
    # 无行业命中：用标题或正文的高权重主题词动态生成类目
    title_kws = _keywords(title, top=4) if title else []
    phrase = (title_kws[0][0] if title_kws else (kw_names[0] if kw_names else ""))
    if phrase and 2 <= len(phrase) <= 8 and kws and kws[0][1] >= 1.8:
        with _LOCK:
            cats = _categories()
            if phrase not in cats and phrase != UNCLASSIFIED:
                cats.insert(len(cats) - 1, phrase)
                _write(CAT_FILE, cats)
        return phrase, kw_names[:6], _role_of(text[:80])
    return UNCLASSIFIED, kw_names[:6], _role_of(text[:80])


def scripts_status(category: str = "", keyword: str = "") -> dict:
    with _LOCK:
        items = _items()
        cats = _categories()
    if category and category != "全部":
        items = [x for x in items if x.get("category") == category]
    if keyword:
        kw = keyword.lower()
        items = [x for x in items if kw in (str(x.get("text") or "") + str(x.get("title") or "") +
                                            str(x.get("note") or "") + " ".join(x.get("keywords") or [])).lower()]
    counts = {}
    for x in _items():
        c = x.get("category") or UNCLASSIFIED
        counts[c] = counts.get(c, 0) + 1
    return {"ok": True, "items": items, "categories": cats, "counts": counts, "total": len(_items())}


def scripts_add(text: str = "", title: str = "", source: str = "", platform: str = "",
                category: str = "", note: str = "", autoCategory: bool = True) -> dict:
    text = str(text or "").strip()
    if len(text) < 4:
        raise ValueError("文案内容太短")
    digest = hashlib.md5(re.sub(r"\s+", "", text).encode("utf-8")).hexdigest()
    with _LOCK:
        items = _items()
        if any(x.get("digest") == digest for x in items):
            return {"ok": True, "duplicate": True, "id": next((x.get("id") for x in items if x.get("digest") == digest), "")}
        kws = [k for k, _ in _keywords(f"{title} {text}", top=6)]
        structure = _role_of(text[:100])
        cat = str(category or "").strip()
        if cat and cat not in _categories():
            cats = _categories()
            cats.insert(len(cats) - 1, cat)
            _write(CAT_FILE, cats)
        if not cat:
            cat = _auto_category(text, title)[0] if autoCategory else UNCLASSIFIED
        rec = {
            "id": f"s{int(time.time() * 1000)}_{digest[:4]}",
            "digest": digest, "text": text, "title": str(title or "")[:200],
            "source": str(source or ""), "platform": str(platform or ""),
            "category": cat, "keywords": kws, "structure": structure,
            "note": str(note or ""), "rewrite": "",
            "at": int(time.time() * 1000),
        }
        items.insert(0, rec)
        _write(ITEM_FILE, items)
    return {"ok": True, "duplicate": False, "item": rec}


def scripts_delete(ids: list[str]) -> dict:
    want = {str(x) for x in (ids or [])}
    with _LOCK:
        items = _items()
        keep = [x for x in items if str(x.get("id")) not in want]
        _write(ITEM_FILE, keep)
    return {"ok": True, "removed": len(items) - len(keep)}


def scripts_update(id: str, category: str = "", note: str = "", text: str = "",
                   rewrite: str = "") -> dict:
    with _LOCK:
        items = _items()
        hit = False
        for x in items:
            if str(x.get("id")) == str(id):
                if category:
                    x["category"] = category
                if note is not None:
                    x["note"] = note
                if text:
                    x["text"] = text
                    x["digest"] = hashlib.md5(re.sub(r"\s+", "", text).encode("utf-8")).hexdigest()
                    x["keywords"] = [k for k, _ in _keywords(f"{x.get('title','')} {text}", top=6)]
                    x["structure"] = _role_of(text[:100])
                if rewrite is not None:
                    x["rewrite"] = rewrite
                hit = True
                break
        _write(ITEM_FILE, items)
    return {"ok": hit}


def scripts_add_category(name: str, keywords: str = "") -> dict:
    name = str(name or "").strip()[:24]
    if not name:
        raise ValueError("分类名不能为空")
    words = [w.strip() for w in re.split(r"[,，、;；\s]+", str(keywords or "")) if w.strip()]
    with _LOCK:
        cats = _categories()
        if name not in cats:
            cats.insert(len(cats) - 1, name)
            _write(CAT_FILE, cats)
        if words:
            km = _cat_keywords()
            km[name] = list(dict.fromkeys(km.get(name, []) + words))
            _write(CAT_KW_FILE, km)
    return {"ok": True, "categories": cats}


def scripts_delete_category(name: str) -> dict:
    name = str(name or "").strip()
    if not name or name == UNCLASSIFIED:
        raise ValueError("该分类不可删除")
    with _LOCK:
        cats = [c for c in _categories() if c != name]
        _write(CAT_FILE, cats)
        km = _cat_keywords()
        km.pop(name, None)
        _write(CAT_KW_FILE, km)
        items = _items()
        for x in items:
            if x.get("category") == name:
                x["category"] = UNCLASSIFIED
        _write(ITEM_FILE, items)
    return {"ok": True, "categories": cats}


def scripts_reclassify() -> dict:
    """按当前词库与自定义分类关键词，对全部文案重新自动归类。"""
    with _LOCK:
        items = _items()
        changed = 0
        for x in items:
            cat, kws, role = _auto_category(str(x.get("text") or ""), str(x.get("title") or ""))
            x["keywords"] = kws
            x["structure"] = role
            if x.get("category") != cat:
                x["category"] = cat
                changed += 1
        _write(ITEM_FILE, items)
    return {"ok": True, "changed": changed, "total": len(items), "categories": _categories()}


def _pick_framework(sents: list[str], roles: list[str], hint: str = "") -> str:
    if hint in FRAMEWORKS:
        return hint
    counts: dict[str, int] = {}
    for r in roles:
        counts[r] = counts.get(r, 0) + 1
    if counts.get("痛点提问", 0) >= 1 and len(sents) <= 5:
        return "PAS"
    if counts.get("方法干货", 0) >= 2:
        return "清单干货"
    if counts.get("案例故事", 0) >= 2:
        return "故事反差"
    if counts.get("数据证据", 0) >= 2:
        return "对比测评"
    if counts.get("观点判断", 0) >= 2:
        return "观点评论"
    return "AIDA"


def _originality(a: str, b: str) -> int:
    """基于 3-gram Jaccard 的与原稿差异度（0-100，仅作参考）。"""
    def grams(s: str) -> set[str]:
        t = re.sub(r"\s+", "", str(s or ""))
        return {t[i:i + 3] for i in range(max(0, len(t) - 2))}
    ga, gb = grams(a), grams(b)
    if not ga or not gb:
        return 0
    return round(100 * (1 - len(ga & gb) / len(ga | gb)))


def _apply_persona_tone(s: str, persona: str, tone: str) -> str:
    if persona == "third":
        s = s.replace("我觉得", "作者认为").replace("我个人", "本人").replace("我", "他").replace("你们", "读者")
    elif persona == "neutral" and tone == "professional":
        s = s.replace("我觉得", "可以看出").replace("我认为", "可以看出")
    return s


def _make_hooks(kws: list[str], role: str, tone: str) -> list[str]:
    topic = kws[0] if kws else "这件事"
    second = kws[1] if len(kws) > 1 else "关键细节"
    if role == "痛点提问":
        return [
            f"很多人卡在「{topic}」上，其实是第一步就想错了。",
            f"关于{topic}，先别急着下结论，把{second}看明白再说。",
            f"为什么同样做{topic}，结果差这么多？差别就在{second}。",
        ]
    if role == "方法干货":
        return [
            f"把{topic}拆开看，其实只有三步，今天一次讲清。",
            f"想弄懂{topic}？先记住{second}这一个判断标准。",
            f"一条视频讲透{topic}：从{second}开始，少走弯路。",
        ]
    if role == "案例故事":
        return [
            f"先说个真实经历，它把{topic}这件事讲得最明白。",
            f"以前我也搞不懂{topic}，直到注意到{second}。",
            f"关于{topic}，有个反直觉的观察值得先看一眼。",
        ]
    return [
        f"今天只聊一件事：{topic}，以及它为什么值得重新看一遍。",
        f"提到{topic}，大多数人忽略了一个前提：{second}。",
        f"如果只看一个指标，{topic}里最该先看的是{second}。",
    ]


def _offline_rewrite(text: str, options: dict) -> dict:
    sents = _split_sentences(text)
    if not sents:
        return {"text": "", "analysis": analyze_text(text), "hooks": [], "framework": "", "originality": 0}
    opts = options or {}
    roles = [_role_of(s) for s in sents]
    kws = [w for w, _ in _keywords(text, top=6)]
    framework = _pick_framework(sents, roles, opts.get("framework", ""))
    tone = opts.get("tone", "natural")
    if tone not in TONE_LABELS:
        tone = "natural"
    persona = opts.get("persona", "first")
    if persona not in PERSONA_LABELS:
        persona = "first"
    creativity = int(opts.get("creativity") or 2)
    creativity = min(3, max(1, creativity))
    target_sec = int(opts.get("targetSec") or 0)
    tone_tr = TRANSITIONS[tone]
    slots = FRAMEWORKS[framework]["slots"]

    # 按框架槽位重排句子；未匹配角色的句子按原序补齐
    buckets: dict[str, list[str]] = {s: [] for s in slots}
    buckets["_rest"] = []
    for s, r in zip(sents, roles):
        if r in buckets and len(buckets[r]) < 3:
            buckets[r].append(s)
        else:
            buckets["_rest"].append(s)
    ordered: list[str] = []
    if creativity == 1:
        ordered = list(sents)
    else:
        for slot in slots:
            ordered.extend(buckets[slot])
        ordered.extend(buckets["_rest"])
    # 深度改写：剔除纯填充句，重排开头
    if creativity >= 3:
        ordered = [s for s in ordered if len(s) >= 8 or any(w in s for w in kws)]
        if not ordered:
            ordered = list(sents)
    # 去重并保持语义顺序稳定
    dedup, seen = [], set()
    for s in ordered:
        if s not in seen:
            seen.add(s)
            dedup.append(_apply_persona_tone(s, persona, tone))
    ordered = dedup or list(sents)

    # 目标时长裁剪（按中文口播约 4 字/秒）
    if target_sec > 0:
        limit = max(40, target_sec * 4)
        trimmed = []
        for s in ordered:
            cur = sum(len(x) for x in trimmed)
            if cur + len(s) > limit and trimmed:
                break
            trimmed.append(s)
        ordered = trimmed or ordered[:1]

    hooks = _make_hooks(kws, roles[0], tone)
    if creativity >= 2:
        ordered[0] = hooks[0]
    body_lines = []
    for i, s in enumerate(ordered):
        if i > 0 and i % 2 == 0 and creativity >= 2:
            body_lines.append(tone_tr[(i // 2 - 1) % len(tone_tr)] + s)
        else:
            body_lines.append(s)
    # 每两句成一段，保留口播停顿与层次，避免整篇挤成一坨
    paras = ["\n".join(body_lines[i:i + 2]) for i in range(0, len(body_lines), 2)]
    body = "\n\n".join(paras)
    keep_cta = opts.get("keepCta", True) is not False
    cta = ""
    if keep_cta and "行动引导" not in roles:
        cta = f"关于{kws[0] if kws else '这个话题'}，你最想先看哪一点？留言告诉我，下一条接着拆。"
    analysis = analyze_text(text)
    originality = _originality(text, body)
    header = (f"【结构拆解】框架：{FRAMEWORKS[framework]['label']} ｜ 视角：{PERSONA_LABELS[persona]} ｜ "
              f"语气：{TONE_LABELS[tone]} ｜ 强度：{CREATIVITY_LABELS[creativity]}\n"
              f"【核心关键词】{' / '.join(kws[:6]) or '未提炼'}\n"
              f"【备选开场】\n" + "\n".join(f"{i + 1}. {h}" for i, h in enumerate(hooks)))
    footer = (f"\n【收尾 CTA】{cta}" if cta else "") + f"\n【与原文差异度】约 {originality}%"
    return {
        "text": header + "\n\n【口播正文】\n" + body + footer,
        "analysis": analysis, "hooks": hooks, "framework": framework, "originality": originality,
    }


_STYLE_MAP = {
    "AIDA": "AIDA", "PAS": "PAS", "SCQA": "SCQA",
    "痛点开场": "PAS", "方法干货": "清单干货", "口播优化": "", "提炼短句": "",
    "深度重构": "", "对比测评": "对比测评", "观点评论": "观点评论",
}


def scripts_rewrite(text: str = "", style: str = "口播优化", cfg: dict | None = None,
                    options: dict | None = None) -> dict:
    txt = str(text or "").strip()
    if not txt:
        raise ValueError("请先选择要改写的文案")
    opts = dict(options or {})
    st = str(style or "")
    if st in _STYLE_MAP and not opts.get("framework"):
        opts["framework"] = _STYLE_MAP[st]
    if st == "提炼短句":
        opts.setdefault("creativity", 3)
        opts.setdefault("targetSec", 30)
    opts.setdefault("creativity", 2)
    sents = _split_sentences(txt)
    base = _offline_rewrite(txt, opts)

    llm = cfg or {}
    if not llm:
        try:
            from backend import vtranslate as vt
            llm = vt._llm_cfg() or {}
        except Exception:
            llm = {}
    if llm.get("baseUrl") and llm.get("apiKey"):
        industry = str(opts.get("industry") or "不限行业").strip()
        audience = str(opts.get("audience") or "泛兴趣用户").strip()
        system = (
            "你是通用短视频文案编导，不预设任何行业或商业目的。按用户给定的框架、视角、语气、时长与原创强度做二次创作；"
            "严格保留原文事实与数字，不编造、不夸大、不添加原文没有的承诺；直接输出可拍摄口播稿。"
        )
        prompt = (
            f"行业/主题：{industry}\n目标受众：{audience}\n叙事框架：{FRAMEWORKS.get(opts.get('framework',''), {}).get('label','按内容自选最合适框架')}\n"
            f"视角：{PERSONA_LABELS.get(opts.get('persona','first'),'第一人称亲历')}\n"
            f"语气：{TONE_LABELS.get(opts.get('tone','natural'),'自然口语')}\n"
            f"目标时长：{opts.get('targetSec') or '不作限制'} 秒（中文约 4 字/秒）\n"
            f"原创强度：{CREATIVITY_LABELS.get(int(opts.get('creativity') or 2),'中度重构')}\n"
            f"保留收尾 CTA：{'是' if opts.get('keepCta', True) else '否'}\n\n"
            "请按以下结构输出：\n【结构拆解】\n【备选开场】（3 条，角度各不相同）\n【口播正文】\n【收尾 CTA】\n【标题建议】（2 条）\n\n"
            "原稿：\n" + txt
        )
        try:
            url = str(llm["baseUrl"]).rstrip("/") + ("" if str(llm["baseUrl"]).rstrip("/").endswith("/chat/completions") else "/chat/completions")
            payload = json.dumps({"model": llm.get("model") or "gpt-4o-mini",
                                  "messages": [{"role": "system", "content": system},
                                               {"role": "user", "content": prompt}],
                                  "temperature": 0.7 if int(opts.get("creativity") or 2) >= 2 else 0.3}).encode("utf-8")
            req = urllib.request.Request(url, data=payload, headers={
                "Content-Type": "application/json", "Authorization": f"Bearer {llm['apiKey']}"})
            with urllib.request.urlopen(req, timeout=60) as r:
                d = json.loads(r.read().decode("utf-8"))
            out = (d.get("choices") or [{}])[0].get("message", {}).get("content", "").strip()
            if out:
                return {"ok": True, "text": out, "engine": "AI 精改", **{k: base[k] for k in ("analysis", "hooks", "framework")},
                        "originality": _originality(txt, out)}
        except Exception:
            pass
    return {"ok": True, "text": base["text"], "engine": "本地结构重构",
            "analysis": base["analysis"], "hooks": base["hooks"],
            "framework": base["framework"], "originality": base["originality"], "sentences": len(sents)}


def scripts_compose(ids: list[str], style: str = "口播优化", options: dict | None = None) -> dict:
    """把勾选的多条文案按结构角色与主题重排，生成一篇二次创作草稿。"""
    want = {str(x) for x in (ids or [])}
    with _LOCK:
        picked = [x for x in _items() if str(x.get("id")) in want]
    role_order = ["开场钩子", "痛点提问", "案例故事", "数据证据", "方法干货", "观点判断", "行动引导"]
    picked.sort(key=lambda x: role_order.index(x.get("structure") or "") if (x.get("structure") or "") in role_order else 99)
    outline = [f"{i + 1}. [{x.get('category') or UNCLASSIFIED} / {x.get('structure') or '正文'}] "
               f"{(x.get('title') or str(x.get('text') or ''))[:48]}" for i, x in enumerate(picked)]
    joined = "\n".join(str(x.get("text") or "").strip() for x in picked)
    draft = scripts_rewrite(joined, style, options=options)
    return {"ok": True, "outline": outline, "text": draft["text"], "engine": draft["engine"],
            "analysis": draft["analysis"], "hooks": draft["hooks"], "framework": draft["framework"],
            "originality": draft["originality"], "count": len(picked)}


def scripts_export(ids: list[str] | None = None, format: str = "md") -> dict:
    with _LOCK:
        items = _items()
    want = {str(x) for x in (ids or [])}
    sel = [x for x in items if not want or str(x.get("id")) in want]
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    fmt = str(format or "md").lower()
    fn = f"文案整理_{time.strftime('%Y%m%d%H%M%S')}.{fmt}"
    out = EXPORT_DIR / fn
    if fmt == "docx":
        from backend import docx_out
        blocks = []
        for x in sel:
            blocks.append({"type": "section", "title": f"{x.get('category') or UNCLASSIFIED} · {x.get('title') or '未命名'}", "text": ""})
            for line in str(x.get("text") or "").split("\n"):
                if line.strip():
                    blocks.append({"type": "p", "text": line.strip()})
            if x.get("rewrite"):
                blocks.append({"type": "section", "title": "二次创作稿", "text": ""})
                for line in str(x.get("rewrite")).split("\n"):
                    if line.strip():
                        blocks.append({"type": "p", "text": line.strip()})
        r = docx_out.write_docx(out, title="文案整理", blocks=blocks)
        return {"ok": True, "file": r["file"], "count": len(sel)}
    if fmt == "csv":
        import csv
        with open(out, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["分类", "结构", "关键词", "标题", "来源", "文案", "二创稿", "备注", "时间"])
            for x in sel:
                w.writerow([x.get("category", ""), x.get("structure", ""), " ".join(x.get("keywords") or []),
                            x.get("title", ""), x.get("source", ""), x.get("text", ""), x.get("rewrite", ""),
                            x.get("note", ""),
                            time.strftime("%Y-%m-%d %H:%M", time.localtime((x.get("at") or 0) / 1000))])
    else:
        lines = [f"# 文案整理（{len(sel)} 条）", ""]
        for x in sel:
            lines += [f"## [{x.get('category') or UNCLASSIFIED}] {x.get('title') or '未命名'}", "",
                      str(x.get("text") or "")]
            if x.get("rewrite"):
                lines += ["", "### 二次创作稿", "", str(x.get("rewrite"))]
            lines.append("")
        out.write_text("\n".join(lines), encoding="utf-8")
    return {"ok": True, "file": str(out), "count": len(sel)}


def scripts_export_draft(text: str = "", title: str = "二次创作稿") -> dict:
    """把二次创作台当前草稿排版导出为 Word 文档。"""
    from backend import docx_out
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    out = EXPORT_DIR / f"二创稿_{time.strftime('%Y%m%d%H%M%S')}.docx"
    r = docx_out.write_docx(out, text=text, title=str(title or "二次创作稿")[:120])
    return {"ok": True, "file": r["file"], "blocks": r["blocks"], "size": r["size"]}
