# 拾影 · 集流 — Liquid Glass 高级化视觉规范

> 版本：2026-12-28 W52 · Phase 1（已同步 Phase 2 可读性/结构最小修正）· 视觉设计架构师
> 基线：`src/theme.css`、`src/app.css`、`src/App.tsx` 与 `http://127.0.0.1:8891` 实拍界面
> 配套交付：`拾影集流_LiquidGlass高级化设计稿_2026-12-28_W52.html`、`拾影集流_LiquidGlass高级化设计图_2026-12-28_W52.png`
> 对齐依据：`拾影集流_LiquidGlass体验与性能规范_2026-12-28_W52.md` §1.5–1.7 / §2.2

---

## 0. 方向一句话

**不换风格、不删玻璃**：保留既有 macOS Liquid Glass 语言与 `#0d1017 / #eef1f7 / 品牌蓝` 色系，把「大面积无差别高模糊 + 高饱和彩虹光池 + 粗描边」升级为「低饱和冷光池 + 按 Z 轴分层的透射 + 1px 方向性镜面 rim + 厚度边缘」的成品级光学系统。

---

## 1. 设计原则（5 条）

1. **玻璃要有可折射的内容**：底层环境光池低饱和、大尺度、缓慢，玻璃不是盖在纯色上，而是盖在可辨识的光影结构上；禁用噪点与扫光装饰。
2. **模糊按 Z 轴分层，不搞全局统一值**：侧栏/顶栏最实、内容薄片最透、卡片中等、浮层最清亮。每一层的 blur / saturate / fill 独立定义。
3. **三层光学构造缺一不可**：① 折射层 `backdrop-filter: blur() saturate() brightness()`；② 镜面高光层（1px 渐变 rim + 顶部锐利 specular + 斜向柔和反光，反光置于文字之下）；③ 厚度边缘层（底部 2px 内阴影 + 接触投影）。
4. **可读性与透射并存**：以 Phase 2 光池峰值 WCAG 2.1 合成实测为准——全部正文/次级/元信息/徽章/按钮文字 ≥ **4.5:1**，非文本焦点环与控制边界 ≥ **3:1**；深色 `0 1px 2px rgba(0,0,0,.34)` 文字阴影仅作额外保险、不计入对比度。只微调文字色与 ≤60px 局部衬底，不把整张卡片改成不透明。
5. **克制使用品牌蓝**：延续品牌蓝血统但降饱和（深 `#86a7f2` / 浅 `#365cc8`），只用于焦点、选中指示与关键操作；任务行与画质行不再各自套独立玻璃卡。

---

## 2. 玻璃分层配方（可直接落地）

### 2.1 Z 轴层级表

| 层级 | 用途 | 深色 fill | 浅色 fill | blur | saturate | 圆角 |
|---|---|---|---|---|---|---|
| L0 | 环境光池画布 | `#0b0f18` + 冷光池 | `#e8edf6` + 冷光池 | — | — | — |
| L1 | 侧栏 / 顶栏（chrome） | `rgba(32,41,59,.72 → .62)` | `rgba(255,255,255,.74 → .58)` | 32px / 30px | 145% / 140% | 18px |
| L2 | 内容区薄片（sheet） | `rgba(21,28,42,.26 → .18)` | `rgba(255,255,255,.28 → .20)` | 16px | 130% / 125% | 18px |
| L3 | Hero / 内容卡片 | `rgba(37,47,68,.54 → .42)` | `rgba(255,255,255,.74 → .56)` | 22px / 20px | 145% / 140% | 16px |
| L4 | 浮层 / 弹窗 | `rgba(60,74,102,.94 → .88)` + 单层 40% 衬底（透射 3.6–7.2%） | `rgba(255,255,255,.95 → .89)` + 单层 40% 衬底（透射 3.0–6.6%） | 36px / 34px | 160% / 150% | 20px |
| 内凹 | 输入框 / 搜索条 | `rgba(8,13,22,.44)` | `rgba(226,234,247,.50)` | 10px | 140% | 10px |

> 关键改动：原 `theme.css` 全局 `--glass-blur: 26–28px` / `--glass-sat: 170–180%` 被拆分为上述 5 组层级令牌；原 5 段对称 `--glass-rim`（左上亮、中部亮、右下亮）改为 135° 单向渐变 rim。

### 2.2 三层 CSS 基元

```css
.glass {
  position: relative;
  background-image: var(--fill);
  backdrop-filter: blur(var(--blur)) saturate(var(--sat)) brightness(var(--bri, 1));
  -webkit-backdrop-filter: blur(var(--blur)) saturate(var(--sat)) brightness(var(--bri, 1));
  border-radius: var(--r, 16px);
  /* ③ 厚度边缘层：接触阴影 + 投影 + 顶部镜面高光 + 底部厚度内影 */
  box-shadow:
    var(--sh),
    inset 0 1px 0 var(--spec-top),
    inset 0 -1px 0 var(--spec-bot),
    inset 0 -2px 3px -1px var(--edge-depth);
}
/* ② 斜向柔和反光：≤13% 不透明度，z-index:0，位于文字之下 */
.glass::after {
  content: ''; position: absolute; inset: 0; border-radius: inherit;
  pointer-events: none; z-index: 0;
  background: linear-gradient(126deg, var(--sheen) 0%, transparent 34%, transparent 82%, rgba(255,255,255,.02) 100%);
}
/* ② 1px 方向性渐变 rim light（mask-composite 只保留 1px 边） */
.glass::before {
  content: ''; position: absolute; inset: 0; border-radius: inherit; padding: 1px;
  pointer-events: none; z-index: 3;
  background: var(--rim-grad);
  -webkit-mask: linear-gradient(#000 0 0) content-box, linear-gradient(#000 0 0);
  -webkit-mask-composite: xor; mask-composite: exclude;
}
.glass > * { position: relative; z-index: 1; }
```

**结构解耦（P1 必须）**：L2 不得作为 `.content` 的类与内部 L3 卡片形成嵌套 `backdrop-filter`（双重 backdrop root，滚动 ~9.6 MPx/帧且 L3 二次采样变浑）。将 L2 抽为与 `.app-shell` 平级的静态绝对层：

```css
.content-backdrop {
  position: absolute; top: 14px; right: 14px; bottom: 14px; left: 250px;
  z-index: 1; pointer-events: none;
}
.app-shell { position: relative; z-index: 2; /* .content 不带 backdrop-filter */ }
```

导航选中指示条依赖 `::before` 绝对定位，`.side-item` 必须声明 `position: relative`，否则 2px 蓝条会纵贯整个侧栏高度。

### 2.3 环境与阴影具体数值

```css
/* 深色 */
--bg: #0b0f18;
--pool-1: rgba(58,106,214,.34);   /* 钴蓝，左上 */
--pool-2: rgba(108,120,206,.24);  /* 长春花，右上 */
--pool-3: rgba(40,138,166,.21);   /* 冰青，右下 */
--pool-4: rgba(98,90,172,.18);    /* 灰紫，左下 */
--ribbon: rgba(122,160,242,.13);  /* 122° 斜向光带，给玻璃折射主体 */
--rim-grad: linear-gradient(135deg,
  rgba(230,240,255,.68) 0%, rgba(230,240,255,.14) 28%,
  rgba(230,240,255,.05) 62%, rgba(230,240,255,.30) 100%);
--spec-top: rgba(232,242,255,.36);
--spec-bot: rgba(232,242,255,.06);
--edge-depth: rgba(0,0,0,.28);
--sheen: rgba(255,255,255,.13);
--shadow-chrome: 0 22px 52px -24px rgba(0,0,0,.68), 0 2px 6px -2px rgba(0,0,0,.34);
--shadow-card:   0 16px 38px -20px rgba(0,0,0,.56), 0 1px 3px rgba(0,0,0,.22);
--shadow-pop:    0 40px 90px -28px rgba(0,0,0,.82), 0 6px 18px -6px rgba(0,0,0,.50);

/* 浅色 */
--bg: #e8edf6;
--pool-1: rgba(88,134,222,.20); --pool-2: rgba(118,158,222,.16);
--pool-3: rgba(96,178,202,.14); --pool-4: rgba(142,154,214,.12);
--ribbon: rgba(255,255,255,.24);
--rim-grad: linear-gradient(135deg,
  rgba(255,255,255,.98) 0%, rgba(255,255,255,.42) 30%,
  rgba(130,154,196,.34) 70%, rgba(255,255,255,.86) 100%);
--spec-top: rgba(255,255,255,.96); --spec-bot: rgba(255,255,255,.42);
--edge-depth: rgba(58,82,126,.11); --sheen: rgba(255,255,255,.24);
--shadow-chrome: 0 22px 48px -26px rgba(38,58,98,.30), 0 2px 6px -2px rgba(38,58,98,.12);
--shadow-card:   0 16px 36px -22px rgba(38,58,98,.26), 0 1px 3px rgba(38,58,98,.08);
--shadow-pop:    0 38px 84px -30px rgba(30,48,86,.38), 0 6px 16px -6px rgba(30,48,86,.18);
--g-pop: linear-gradient(rgba(248,251,255,.40), rgba(248,251,255,.40)),
         linear-gradient(156deg, rgba(255,255,255,.95) 0%, rgba(248,251,255,.89) 56%, rgba(244,249,255,.92) 100%);
```

深色 `--g-pop` 第一层为 `linear-gradient(rgba(12,18,30,.40), rgba(12,18,30,.40))`；**弹窗本身不得再叠第二层衬底**，否则三层叠加会把有效透射压到 0.94–1.96%（实际不透明）。

### 2.4 光池设计要点

- 4 个低饱和 radial-gradient（14%–34%）+ 1 条 122° 宽光带；全部为冷色（钴蓝 / 长春花 / 冰青 / 灰紫），**禁止粉、洋红、橙、香槟金**。
- 相比基线 `body::before` 的 80% 蓝 / 64% 紫 / 54% 青 / 54% 粉 + `blur(34px) saturate(180%)`，新光池无需大 blur 即柔和不刺眼，且能透过 L2 薄片被 L3/L4 玻璃真实折射。
- **删除 `body::after` 的 SVG feTurbulence 噪点层**（基线 `opacity:.30; mix-blend-mode: soft-light`）——噪点会让玻璃显脏、显廉价。
- 缓慢漂移动画保留但控制在 `translate3d(±1%, ±1%)` / 30s，静止/滚动/任务刷新期暂停（`[data-busy]` + `animation-play-state: paused`），并遵守 `prefers-reduced-motion`。

---

## 3. 深浅双主题完整令牌

| 语义 | 深色 | 浅色 | 说明 |
|---|---|---|---|
| `--bg` | `#0b0f18` | `#e8edf6` | 延续原 `#0d1017` / `#eef1f7` 冷色血统 |
| `--ink` | `#eef2fa` | `#162033` | 正文（L2 8.65 / L2 11.45，均 ≥4.5:1） |
| `--ink-2` | `#bcc7da` | `#3c4a60` | 次级正文（≥5.69 / ≥6.30:1） |
| `--muted` | `#a8b6cd`（原 `#8a98b0`） | `#4e5c74`（原 `#63728a`） | 元信息：深 L1/L2/L3/内凹 6.12/4.73/5.26/6.28；浅 5.54/4.75/5.52/6.36/4.97 |
| `--hairline` | `rgba(192,210,240,.12)` | `rgba(38,56,92,.11)` | 仅装饰性分隔细线（边界对比度 ~1.6:1，不可作必需控件边界） |
| `--hairline-2` | `rgba(192,210,240,.20)` | `rgba(38,56,92,.19)` | 控件装饰边；必需控件须叠加 `--accent-line` 或双色描边 |
| `--accent` | `#86a7f2`（选中/图标/边不变） | `#2b4eb4`（原 `#365cc8`） | 降饱和品牌蓝血统，不单独承担深色蓝字 |
| `--accent-ink` | `#9ab8f5` | `#2b4eb4` | 蓝色文字：深 L1/L2/L3/内凹 6.31/4.88/5.42/6.47；浅 ≥5.17 |
| `--btn-ink` | `#0d1017` | `#ffffff` | 主按钮文字：深 7.19/5.21；浅起端改 `#456ad0` 后 4.97/6.76 |
| `--badge-scrim` | `linear-gradient(rgba(10,15,26,.42), ...)` | `linear-gradient(rgba(255,255,255,.78), ...)` | 仅徽章自身 ~20×60px 局部衬底，卡片透射不变 |
| `--badge-good / --badge-warn / --badge-bad` | `#72d7b3 / #e7c484 / #f09690` | `#0a6e52 / #7c5710 / #a83434` | 徽章文字，配局部衬底后全部 ≥5.13:1 |
| `--good / --warn / --bad / --bad-ink` | `#72d7b3 / #e7c484 / #f09690 / #f5a49e` | `#075e46 / #6e4d0d / #9e2d2d` | 行内状态文字：深 `--bad-ink` L2 4.94；浅 L2 5.47/5.40/5.14 |
| `--accent-bg / --accent-line` | `rgba(134,167,242,.14) / .34` | `rgba(54,92,200,.10) / .30` | 选中底色与细边 |
| `--track` | `rgba(255,255,255,.10)` | `rgba(30,48,84,.10)` | 进度条轨道 |
| `--ink-shadow` | `0 1px 2px rgba(0,0,0,.34)` | `none` | 深色玻璃文字可读性衬底 |

### CSS 变量映射建议（对齐 `src/theme.css`）

保留原变量名 `--glass-fill / --glass-fill-soft / --glass-fill-strong / --glass-sheet / --glass-inset / --glass-blur / --glass-blur-sm / --glass-sat / --glass-rim / --glass-rim-soft / --glass-hairline / --glass-shadow / --glass-shadow-sm / --glass-inner` 以减少改动面，新增：

```css
--glass-blur-chrome: 32px;  --glass-blur-sheet: 16px;
--glass-blur-card: 22px;    --glass-blur-pop: 36px;
--glass-sat-chrome: 145%;   --glass-sat-sheet: 130%;
--glass-sat-card: 145%;     --glass-sat-pop: 160%;
--glass-rim-directional: ...; /* 135° 1px 渐变 rim */
--glass-edge-depth: ...;      /* 底部 2px 厚度内影 */
--glass-pop-scrim: ...;       /* 弹窗局部实底衬层 */
```

---

## 4. 尺度：圆角 / 字阶 / 间距

- **圆角**：应用容器与侧栏 `18px`，Hero 与卡片 `16px`，弹窗 `20px`，控件/输入框 `10px`，小按钮/徽章 `8px`，胶囊 `999px`。禁止退化为 6/8/10px 纸质卡片尺度。
- **字号阶梯**：页面主标题 `22px / 1.3 / 640`；弹窗标题 `14.5px / 620`；卡片标题与品牌 `13–14.5px / 620`；正文 `12.5–13px / 1.55`；次级与元信息 `10.5–11.5px`；眉标 `9.5px / 0.22em / 680`。
- **间距标尺**：shell padding `14px`、panel gap `12px`、grid gap `16px`、卡片内边距 `16–18px`、Hero 内边距 `22–24px`、行高 `36px`（导航）/ `30px`（控件）。
- **字体栈**：`'SF Pro Display', -apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', 'Microsoft YaHei', sans-serif`；数字与进度 `font-variant-numeric: tabular-nums`。

---

## 5. 关键组件视觉规范

| 组件 | 默认 | 悬停 | 选中 / 焦点 | 禁用 / 错误 |
|---|---|---|---|---|
| 导航项 | 透明底，`--ink-2`，图标 78%；`.side-item` 须 `position:relative` | `--g-row` 底，`--ink` | `--accent-bg` + `inset 0 0 0 1px --accent-line` + 左侧 2px 指示条（文字 `--accent-ink`）；**不用 1.5–2px 实心蓝框** | 图标 45% |
| 主按钮 | 深 `#7c9df0→#5f82df` + 文字 `#0d1017`（7.19/5.21）；浅 `#456ad0→#2e53bf` + 白字（4.97/6.76）；顶部 1px 内高光 + 柔和投影 | `brightness(1.06)`，不加扫光 | `inset 0 1px 0` + 焦点环 `2px solid #9ab8f5`(深)/`#2b4eb4`(浅) + `outline-offset:2px` | `opacity:.5` |
| 次按钮 | `--g-row` + `--hairline-2` + 顶高光 | 底稍亮，边转 `--accent-line` | 同上 | `opacity:.5` |
| 徽章 | 文字 `--accent-ink / --badge-good / --badge-warn / --badge-bad / --muted` + 局部 42% 暗衬底（深）/ 78% 白衬底（浅），全部 ≥4.89:1（深）/ ≥5.13:1（浅） | — | — | — |
| 卡片 | L3 玻璃 + 16px 圆角 + 头部分隔细线；不得作为 L2 的子 backdrop-filter | 不整卡上浮，仅内部行反馈 | — | — |
| 任务 / 画质行 | **同卡片内细分隔线**，无独立 backdrop-filter | `--g-row` 底 | `--accent-bg` + `inset 0 0 0 1px --accent-line` | 行内错误字深 `--bad-ink`、浅 `--bad` |
| 输入框 | `--g-inset` 局部实底 + 双色描边（顶亮 rim + 底 1px `rgba(0,0,0,.45)`） | 边转 `--hairline-2` | 边转 `--accent-line` + 焦点环 | `--bad` 边框与说明文字 |
| 弹窗 | L4 玻璃 + `--g-pop` **单层 40% 衬底**（透射 3.0–7.2%）+ 1px 亮 rim + 底部厚度内影 | — | 局部遮罩仅覆盖右半区并渐隐，左侧主界面保持全清晰 | — |

---

## 6. 反模式清单（会让 Liquid Glass 显廉价）

1. **全屏高饱和彩虹极光 + 噪点**：粉/紫/青/橙 54–80% 叠加 `saturate(180%)` 与 `feTurbulence`，玻璃变成糖纸且发脏。
2. **全局统一高模糊**：所有层级一律 26–28px，侧栏与卡片糊成同一片奶白，Z 轴消失。
3. **对称 5 段白描边**：左上/中部/右下都亮，像塑料反光贴而非单向光源下的真玻璃。
4. **高饱和蓝粗描边**：`.side-item[data-active]` / `.card` 的 `1.5–2px solid --select-ring` 像表单错误态，破坏通透感。
5. **逐行独立玻璃卡**：任务行、画质行每行套 `backdrop-filter` + 阴影，视觉碎裂且性能开销大。
6. **扫光 / 闪光动画**：`.btn::after` 斜向扫光在静止桌面应用里显廉价；反光应静止、柔和、≤13%。
7. **暖色系漂移**：暖石墨、象牙纸、香槟铜、宣纸纹理与本产品的冷光玻璃语言冲突。
8. **为可读性把玻璃做成不透明**：正确做法是文字色微调 + ≤60px 局部衬底 + 轻文字阴影，而非删除透射；L4 叠加 ≥2 层衬底会把有效透射压至 <2%（实际不透明）。
9. **深色主按钮用白字压浅蓝渐变**：`#fff` on `#7c9df0→#5f82df` 仅 2.65–3.66:1；深色改用 `#0d1017` 文字，蓝渐变与高光不动。
10. **L2/L3 嵌套 backdrop-filter**：父 `.content.g-sheet` 与子卡片互相嵌套形成双重 backdrop root，滚动 ~9.6 MPx/帧且 L3 二次模糊变浑；L2 必须抽为平级静态 `.content-backdrop`。

---

## 7. 给 Phase 3 的工程落地要点

1. **只改材质层，不动业务逻辑**：优先改造 `src/theme.css` 与 `src/app.css` 的 `.glass-panel / .sidebar / .content / .card / .hero / .modal / .drawer / .progress-dock`；`App.tsx` 结构无需改动，仅按需给顶栏补一个轻量 header。
2. **新增 `.glass` 基元并复用**：用 `::before` 渐变 rim + `::after` 斜向反光统一替换现有 5 段 `--glass-rim` 与 `background-clip: padding-box, border-box` 写法；注意 `.glass > * { position: relative; z-index: 1 }` 保证文字在反光之上。
3. **删除 `body::after` 噪点层**，把 `body::before` 极光改为 4 个低饱和冷光池 + 1 条 122° 光带，移除 `filter: blur(26–34px) saturate(180%)`（radial-gradient 本身已足够柔和，可省一次全屏合成）。
4. **逐项撤销 `app.css` 第 949–969 行「高可视度边框」覆盖**：特别是 `.card/.hero/.progress-dock/.modal/.side { border: 1px solid var(--line) !important }` 与 `.hist-stat/.format-row/.fj-mod-card` 的 `1.5–2px solid --select-ring`，改为 1px 方向性 rim + 局部 `--accent-line`。
5. **弹窗可读性（Phase 2 修正）**：仅在 `--g-pop` 中保留**单层 40% 衬底**（深 `rgba(12,18,30,.40)` / 浅 `rgba(248,251,255,.40)`），删除 `.modal` 上额外 66%/64% 一层；blur 36/34px、sat 160/150%、brightness(1.04)、135° 1px rim 与厚度内影**一像素不改**，有效透射回到 3.0–7.2%，弹窗正文对比度全部 ≥4.5:1。
6. **L2 平级解耦与导航定位（Phase 2 修正）**：`.content` 去掉 `g-sheet`，新增与 `.app-shell` 平级的 `.content-backdrop.glass.g-sheet`（`top/right/bottom:14px; left:250px; z-index:1; pointer-events:none`），`.app-shell` 设 `z-index:2`；`.side-item` 补 `position:relative` 防止激活蓝条纵贯侧栏。
7. **对比度维护红线（Phase 2 §1.7）**：光池单池 alpha 深 ≤34%、浅 ≤20%；L2/L3 fill 下调 >4 个百分点或 `brightness()` 上调 >0.04 必须重跑合成表；`text-shadow` 不得作为达标依据；新增状态色须同时给深浅两套值并附实测对比度。
8. **性能与兼容**：同时生效的 `backdrop-filter` 元素 ≤6 个、任务/画质/表格行 0 个；静止/滚动/任务刷新期暂停光池漂移；`@supports not (backdrop-filter: blur(1px))` 时回退到较实的半透明底色并保留 rim/厚度；`mask-composite` 同时写 `-webkit-mask-composite: xor`；尊重 `prefers-reduced-motion`。
9. **验收对照**：以 `http://127.0.0.1:8891` 的 1440×900 浅色/深色双主题实拍为 Before，逐项核对 L1–L4 模糊差异可见、1px rim 清晰、浮层确实透射（非不透明板）、弹窗正文不被底层穿透、无噪点/扫光、卡片圆角 16px、全部文字 ≥4.5:1。
