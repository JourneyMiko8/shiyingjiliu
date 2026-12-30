# 拾影 · 集流 — Liquid Glass 高级化前端落地方案

> 版本：2026-12-28 W52 · Phase 3 · 前端工程专家
> 配套令牌：`docs/theme.liquidglass_2026-12-28_W52.css`（纯 CSS，可直接替换 `src/theme.css`）
> 上游输入：`docs/拾影集流_LiquidGlass视觉规范_2026-12-28_W52.md`（Phase 1）、`docs/拾影集流_LiquidGlass体验与性能规范_2026-12-28_W52.md`（Phase 2）、`docs/拾影集流_LiquidGlass高级化设计稿_2026-12-28_W52.html`
> **交付边界**：本方案只产出规格与令牌草案，**未修改 `src/` 下任何源码**，未修改 Phase 1/2 文档，**零新增依赖**，等待用户确认后落地。

---

## 0. 红线与最终口径（先读）

**保留并升级 Liquid Glass**：透射、`backdrop-filter` 分层模糊、135° 单向 1px 镜面 rim、顶 1px specular、斜向柔反光 ≤13%、底部 2px 厚度内影、低饱和冷光池——五项光学要素齐全。一切可读性、性能、结构修正都**不得删玻璃、不得取消 `backdrop-filter`、不得改为贴边或暖色纸质风格**。

| 维度 | 最终落地口径 |
|---|---|
| 色系 | 深色 `#0d1017` / 浅色 `#eef1f7` / 品牌蓝血统；低饱和冷光池（深单池 ≤34%、浅单池 ≤20%），禁粉/洋红/橙/香槟金、禁噪点与扫光 |
| 圆角 | 容器/侧栏 18px、Hero/卡片 16px、弹窗 20px、控件/输入 10px、小控件/徽章 8px |
| 分层模糊 T0 | L1 侧栏顶栏 32/30px·145/140%、L2 内容薄片 16px·130/125%、L3 卡片 22/20px·145/140%、L4 浮层 36/34px·160/150%；内凹令牌 10px·140% |
| 光学三层 | ① `blur() saturate() brightness()`；② 135° 1px mask rim + 顶 1px specular + ≤13% 126° 柔反光（z=0 在文字下）；③ 底 2px 厚度内影 + 接触投影 |
| P0 深色 | 主按钮文字 `#fff→#0d1017`；`--muted #8a98b0→#a8b6cd`；新增 `--accent-ink #9ab8f5`、`--bad-ink #f5a49e`；徽章局部 42% 暗衬底；玻璃参数一像素不动 |
| P0 浅色 | `--muted #63728a→#4e5c74`；交互文字 `--accent #365cc8→#2b4eb4`；徽章文字 `#0a6e52/#7c5710/#a83434` + 78% 白衬底；行内状态 `#075e46/#6e4d0d/#9e2d2d`；主按钮起端 `#456ad0` |
| P0 L4 | 删除 `.modal` 额外 66%/64% 衬底层，仅留 `--g-pop` 单层 40%，有效透射回到深 3.6–7.2% / 浅 3.0–6.6% |
| 结构 | L2 静态背景层与 L3 平级消除嵌套 backdrop root；逐行 `backdrop-filter` 清零；`.side-item position:relative`；交互期暂停 30s 光池漂移；进度条 `transform:scaleX()` |
| 降级 | T0 32/16/22/36 → T1 22/12/16/26 → T2 16/8/12/18，**只降半径与 sat，绝不取消玻璃** |
| 状态语义 | 「已取消」= 中性冷灰 `#a8b6cd`/`#4e5c74` + `×` +「重新开始」，绝不复用绿色或红色 |

---

## 1. 源码基线与行号核对

### 1.1 实测基线（本次实际读取，非推测）

| 文件 | 行数 | 字节数 | 关键事实 |
|---|---:|---:|---|
| `src/theme.css` | 107 | 4 416 | 仅 light/dark 两套旧令牌；L21 `--glass-blur:26px`、L72 `28px`、L23 `--glass-sat:180%`、L74 `170%` |
| `src/app.css` | 1 056 | 57 486 | 29 条标准 `backdrop-filter` + 29 条 `-webkit-` = 58 处出现 |
| `src/App.tsx` | 3 056 | 196 284 | L229 在 `documentElement.dataset.theme` 写主题；8 处进度条 `style={{ width: ... }}` |
| `src/main.tsx` | 6 | 172 | L3 引入 `./app.css`，L4 引入 `./theme.css`（变量由 `html` 挂载，顺序无冲突） |
| `package.json` | 48 | 1 598 | `build: tsc -b && vite build` + `postbuild` 拷贝图标 |
| `vite.config.ts` | 32 | 856 | `base:'./'`、`assetsDir:'app'`、`manualChunks` 拆 `motion`；`server.port:5184` 被 CLI `--port 5191` 覆盖 |
| `launch.cjs` | 104 | 3 633 | 端口 8891，拉起 `server.cjs`（`DIST=dist`，L8–9） |
| `dist/app/index-*.css` | — | **53 104** | 当前生产 CSS 基线 |
| `dist/app/index-*.js` | — | **362 452** | 当前生产 JS 基线 |
| `dist/app/geist-*.woff2` ×5 | — | **76 420** | 7 420 + 15 084 + 16 512 + 29 400 + 8 004 |
| `dist/index.html` | — | 1 131 | 生产 HTML 基线 |

> 生产前端总计（HTML+CSS+JS+字体）= **493 107 B**（不含 `dist/icons/` 静态图片）。

### 1.2 Phase 2 引用行号 vs 当前源码差异表

**`src/` 源码稳定，Phase 2 对真实基线的行号引用全部命中（0 偏移）**：

| Phase 2 引用 | 当前实测位置 | 差异 | 说明 |
|---|---|---|---|
| `app.css` L30 `filter: blur(26px) saturate(180%)` | L30 | 0 | 浅色全屏光池滤镜，须删 |
| `app.css` L40 `filter: blur(34px) saturate(150%)` | L40 | 0 | 深色全屏光池滤镜，须删 |
| `app.css` L43–52 `body::after` feTurbulence 噪点 | L43–52 | 0 | 整段删除 |
| `app.css` L438 `cancelled` 与 `failed` 共用 `--bad` | L438 | 0 | 精确命中，须拆分 |
| `app.css` L836 `.data-table th` 逐行模糊 | L836–837 | 0 | 精确命中，清零 |
| `app.css` L887 `.vt-cfg-col` 逐列模糊 | L887–888 | 0 | 精确命中，清零 |
| `app.css` L907 `.conv-task` 逐行模糊 | L907–908 | 0 | 精确命中，清零 |
| `app.css` L949–969 粗描边 / `!important` 覆盖 | L949–969 | 0 | 精确命中，整段撤销 |
| `theme.css` 全局 `--glass-blur 26–28px / --glass-sat 170–180%` | L21/L72/L23/L74 | 0 | 拆为 L1–L4 分层令牌 |
| `app.css`「28 条 `backdrop-filter` 声明 / 54 处出现」 | **29 条标准 + 29 条 `-webkit-` = 58 处** | **+1 条 / +4 处** | Phase 2 少计 1 条；下表给出完整 29 条清单 |
| `App.tsx` L302 仅 `Escape → setSettingsOpen(false)` | L302 | 0 | 需扩展至 `ClearModal` / `vtEditTask` + focus trap |

**设计稿处于 Phase 2 同步中，行号已漂移，不可硬编码引用**：Phase 2 基线记录 1 093 行 / 71 203 B；本方案定稿时实测 **1 102 行 / 72 265 B（+9 行 / +1 062 B）**。已同步项：`--g-pop` 单层 40%（原 52%/48%）、深色 `--muted #a8b6cd`、`--accent-ink #9ab8f5`、`--btn-ink #0d1017`、`--badge-scrim` 42%、浅色 `--muted #4e5c74`、`--accent #2b4eb4`、`--accent-solid` 起端 `#456ad0`、浅色 `--badge-scrim` 78% 与状态色拆分、`.btn` 已引用 `var(--btn-ink)`。仍待同步项：`position:relative`、`.modal` 额外 66%/64% 衬底、`.card{height:386px}` 与 `.card-body{overflow:hidden}`、嵌套 backdrop root、固定 `viewport width=1400`。**因此本方案所有实施行号一律以 `src/` 实测为准，设计稿仅作视觉对照。**

### 1.3 `src/app.css` 全部 29 条 `backdrop-filter` 逐条处置清单

| # | 行号 | 选择器 | 处置 | 目标层 / 说明 |
|---:|---:|---|---|---|
| 1 | 78 | `.glass-panel` | 改造 | 转为 `.glass` 基元别名（App.tsx 未使用，仅兼容） |
| 2 | 84 | `.glass-frost` | **清零** | App.tsx 未使用，删除该声明 |
| 3 | 107 | `.sidebar` | 升级 | **L1** 32/30px·145/140% + 三层光学 |
| 4 | 182 | `.content` | 迁移 | **L2** 移至 `.content-backdrop` 静态平级层，16px·130/125% |
| 5 | 193 | `.status-pill` | **清零** | 改 `--g-row` + `--hairline`（App.tsx L1168/L1505 使用） |
| 6 | 206 | `.icon-btn` | **清零** | 改 `--g-row` + 顶 specular |
| 7 | 218 | `.notice` | **清零** | 改 `--bad-soft`/`--good-soft` 局部衬底 |
| 8 | 273 | `.hero` | 升级 | **L3** 22/20px·145/140% |
| 9 | 292 | `.url-bar` | **清零** | 内凹在 L3 内会建嵌套 backdrop root，改纯 `--g-inset` |
| 10 | 316 | `.chip` | **清零** | 改 `--g-row` |
| 11 | 331 | `.card` | 升级 | **L3** 22/20px·145/140% |
| 12 | 395 | `.format-row` | **清零** | 逐行禁令：`--g-row` + `--hairline` |
| 13 | 418 | `.task` | **清零** | 逐行禁令：`--g-row` + `--hairline` |
| 14 | 473 | `.wx-banner` | 升级 | **L3** |
| 15 | 486 | `.wx-frame` | 升级 | **L3**（用 `--glass-blur-card`） |
| 16 | 517 | `.wx-dir-bar` | 升级 | **L3** |
| 17 | 550 | `.wx-rec-card` | **清零** | 逐行禁令 |
| 18 | 574 | `.hist-stat` | **清零** | 逐行禁令 |
| 19 | 636 | `.comp-card` | 升级 | **L3** |
| 20 | 677 | `.drawer-mask` | **清零** | 遮罩改纯渐变省 1 层（P2 §3.2） |
| 21 | 686 | `.drawer` | 升级 | **L4** 36/34px·160/150%（保留透射，去重复衬底） |
| 22 | 731 | `.model-select` | **清零** | 内凹控件，改纯 `--g-inset` |
| 23 | 744 | `.progress-dock` | 升级 | **Dock** 26px（T1 18 / T2 12） |
| 24 | 794 | `.modal-mask` | **清零** | 遮罩改左透明→右渐深纯渐变，点击捕获仍全屏 |
| 25 | 803 | `.modal` | 升级 | **L4** 36/34px + 单层 40% `--g-pop` |
| 26 | 836 | `.data-table th` | **清零** | Phase 2 点名，表头不独立模糊 |
| 27 | 887 | `.vt-cfg-col` | **清零** | Phase 2 点名 |
| 28 | 907 | `.conv-task` | **清零** | Phase 2 点名 |
| 29 | 925 | `.fj-mod-card` | 升级 | **L3** |

**收敛目标**：同时生效的 `backdrop-filter` ≤6 个（L1 侧栏 + L2 静态背景 + L3 当前可见卡片/Hero + 当前唯一浮层 + dock；本项目 `.content` 内无独立 topbar，比设计稿少 1 层）；任务/画质/作品/表格/字幕行 **0 个**。内凹令牌 `--glass-blur-inset:10px` 仅保留给独立（未嵌套在 L3 内）场景，避免新增 backdrop root。

---

## 2. 完整双主题 Liquid Glass 令牌表

完整可直接替换文件见 `docs/theme.liquidglass_2026-12-28_W52.css`（19 013 B，纯 CSS，含来源标注 `[P1-规范]` / `[P2-体验]` / `[Derived]` 与旧变量兼容别名）。下表为核验摘要。

### 2.1 L0 / L1–L4 / 内凹配方

| 层 | 深色 fill | 浅色 fill | 深色 blur / sat | 浅色 blur / sat | 圆角 |
|---|---|---|---|---|---|
| L0 光池画布 | `--bg:#0d1017`, `--bg-canvas:#0b0f18`，4 池 `.34/.24/.21/.18` + 122° ribbon `.13` | `--bg:#eef1f7`, `--bg-canvas:#e8edf6`，4 池 `.20/.16/.14/.12` + 122° ribbon `.24` | — | — | — |
| L1 chrome（侧栏/顶栏） | `rgba(32,41,59,.72→.62→.68)` | `rgba(255,255,255,.74→.58→.66)` | 32px / 145% | 30px / 140% | 18px |
| L2 sheet（静态背景层） | `rgba(21,28,42,.26→.18)` | `rgba(255,255,255,.28→.20)` | 16px / 130% | 16px / 125% | 18px |
| L3 card（Hero/卡片） | `rgba(37,47,68,.54→.42→.48)` | `rgba(255,255,255,.74→.56→.62)` | 22px / 145% | 20px / 140% | 16px |
| L4 pop（弹窗/抽屉） | **单层** 40% `rgba(10,15,26,.40)` + `rgba(60,74,102,.94→.88→.90)` | **单层** 40% `rgba(248,251,255,.40)` + `rgba(255,255,255,.95→.89→.92)` | 36px / 160% / `brightness(1.04)` | 34px / 150% / `brightness(1.04)` | 20px |
| 内凹（独立场景） | `rgba(8,13,22,.44)` | `rgba(226,234,247,.50)` | 10px / 140% | 10px / 140% | 10px |
| Dock / Toast L4-lite | 复用 `--g-chrome` / `--g-pop` | 同 | 26 / 24px | 26 / 24px | 16 / 8px |

### 2.2 光学三层与阴影

| 令牌 | 深色 | 浅色 | 来源 |
|---|---|---|---|
| `--rim-grad` | `135deg, rgba(230,240,255,.68/.14/.05/.30)` | `135deg, rgba(255,255,255,.98/.42/.34/.86)` | P1-规范 §2.3，1px mask rim |
| `--spec-top` / `--spec-bot` | `rgba(232,242,255,.36)` / `.06` | `rgba(255,255,255,.96)` / `.42` | P1-规范 §2.3，顶 1px specular |
| `--sheen` | `rgba(255,255,255,.13)` | `rgba(255,255,255,.13)` | 最终口径 ≤13%，位于文字下 z=0 |
| `--edge-depth` | `rgba(0,0,0,.28)` | `rgba(58,82,126,.11)` | 底部 2px 厚度内影 |
| `--shadow-chrome` | `0 22px 52px -24px rgba(0,0,0,.68), 0 2px 6px -2px rgba(0,0,0,.34)` | `0 22px 48px -26px rgba(38,58,98,.30), 0 2px 6px -2px rgba(38,58,98,.12)` | P1-规范 §2.3 |
| `--shadow-card` | `0 16px 38px -20px rgba(0,0,0,.56), 0 1px 3px rgba(0,0,0,.22)` | `0 16px 36px -22px rgba(38,58,98,.26), 0 1px 3px rgba(38,58,98,.08)` | P1-规范 §2.3 |
| `--shadow-pop` | `0 40px 90px -28px rgba(0,0,0,.82), 0 6px 18px -6px rgba(0,0,0,.50)` | `0 38px 84px -30px rgba(30,48,86,.38), 0 6px 16px -6px rgba(30,48,86,.18)` | P1-规范 §2.3 |

### 2.3 P0 可读性修正色值（玻璃 blur/fill 一像素不动）

| 令牌 | 深色原值 → 修正 | 浅色原值 → 修正 | 修正后最坏实测（P2 §1.5） |
|---|---|---|---|
| `--muted` | `#8a98b0 → #a8b6cd` | `#63728a → #4e5c74` | 深 4.73–6.28:1；浅 4.75–6.36:1 |
| `--accent` / `--accent-ink` | `#86a7f2` 不变 / 新增 `#9ab8f5` | `#365cc8 → #2b4eb4`；`--brand-blue:#365cc8` 保留 | 深蓝字 4.88–6.47:1；浅 5.17–6.93:1 |
| `--btn-ink` / `--accent-solid` | `#fff → #0d1017`；渐变 `#7c9df0→#5f82df` 不变 | `#fff`；起端 `#4a70d8 → #456ad0` | 深 7.19 / 5.21:1；浅 4.97 / 6.76:1 |
| `--bad-ink` | 新增 `#f5a49e`（行内错误字） | 行内 `--bad:#9e2d2d` | 深 L2 4.94 / L3 5.67:1 |
| 行内状态 `--good/--warn/--bad` | `#72d7b3 / #e7c484 / #f09690` | `#075e46 / #6e4d0d / #9e2d2d` | 浅 L2 ≥5.14:1，其余 ≥5.39:1 |
| 徽章文字 `--badge-*` | `#72d7b3 / #e7c484 / #f09690` | `#0a6e52 / #7c5710 / #a83434` | 浅 5.13–5.68:1 |
| 徽章局部衬底 `--badge-scrim` | `rgba(10,15,26,.42)`（暗） | `rgba(255,255,255,.78)`（白） | 深 ≥4.89:1；浅 ≥5.13:1 |
| 焦点环 `--accent-ink` + `--focus-halo` | `#9ab8f5` + `rgba(8,12,22,.72)` | `#2b4eb4` + `rgba(255,255,255,.85)` | 任意光池 ≥5:1（门槛 3:1） |
| 已取消 `--neutral` | `#a8b6cd` + `×` | `#4e5c74` + `×` | 中性冷灰，禁绿/红 |

### 2.4 T0 / T1 / T2 / 能力回退（绝不取消玻璃）

| 档位 | 触发条件 | 深色 blur L1/L2/L3/L4 | 浅色 blur | sat L1/L2/L3/L4 | 其他 | 玻璃保真 |
|---|---|---|---|---|---|---|
| **T0** | 默认，DPR≤2 且 B≤12 MPx | 32/16/22/36 | 30/16/20/34 | 145/130/145/160% | 30s 漂移、全 rim/厚度 | 完整 |
| **T1** | B>16 MPx；1920×1080@DPR2；2K@DPR1.5；集显 | **22/12/16/26** | 同半径 | 130/120/130/145% | 暂停漂移、`contain:layout paint`、dock 18px | 模糊+透射+rim+厚度全保留 |
| **T2** | 2K@DPR2；≤4 逻辑核；省电；连续 2s <48fps | **16/8/12/18** | 同半径 | 120/115/120/130% | 暂停漂移、L2 fill +4%（需复核对比度）、dock 12px | 模糊+透射+rim+厚度全保留 |
| 能力回退 | `@supports not (backdrop-filter: blur(1px))` | — | — | — | fill 提高至 88–94%，保留 135° rim / specular / 厚度内影 / 光池 | 非主动删玻璃 |

切换由 `html[data-glass-tier='t0'|'t1'|'t2']` 驱动，令牌文件末尾的覆盖段只重写 `--glass-blur-*` 与 `--glass-sat-*`；初始化按 `devicePixelRatio + innerWidth + hardwareConcurrency`，运行时 rAF 采样（连续 120 帧均值 <48fps 降档，连续 300 帧 ≥57fps 升档，5 s 滞回），偏好设置提供手动覆盖。

---

## 3. 玻璃分层 CSS 实现（可直接套用片段）

### 3.1 L0 光池背景层：替换 `src/app.css` L16–60

删除原 `body::before` 的 80%/64%/54%/54% 高饱和极光与 L30/L40 全屏 `filter: blur() saturate()`，**整段删除 `body::after`（L43–52）SVG feTurbulence 噪点**；替换为：

```css
/* L0：低饱和冷光池 + 122° 宽光带，radial-gradient 本身柔和，无需全屏 filter */
body::before {
  content: '';
  position: fixed;
  inset: -2%;                       /* 覆盖 ±1% 漂移位移，contain:strict 防外扩 */
  z-index: -2;
  pointer-events: none;
  contain: strict;
  will-change: transform;           /* 全应用唯一允许 will-change:transform 的元素 */
  background-color: var(--bg-canvas);
  background-image:
    linear-gradient(122deg, transparent 22%, var(--ribbon) 42%, transparent 64%),
    radial-gradient(min(46%, 720px) min(42%, 480px) at 12% 8%,  var(--pool-1), transparent 68%),
    radial-gradient(min(40%, 660px) min(42%, 460px) at 92% 10%, var(--pool-2), transparent 70%),
    radial-gradient(min(52%, 760px) min(46%, 500px) at 80% 94%, var(--pool-3), transparent 72%),
    radial-gradient(min(44%, 700px) min(42%, 460px) at 6% 92%,  var(--pool-4), transparent 72%),
    radial-gradient(min(60%, 900px) min(50%, 560px) at 50% 48%, var(--center-wash), transparent 76%);
  animation: glassPoolDrift 30s ease-in-out infinite alternate;
}
@keyframes glassPoolDrift {
  0%   { transform: translate3d(-1%, -1%, 0); }
  50%  { transform: translate3d( 1%,  1%, 0); }
  100% { transform: translate3d(-1%,  1%, 0); }
}
html[data-busy='1'] body::before,
html[data-glass-tier='t1'] body::before,
html[data-glass-tier='t2'] body::before { animation-play-state: paused; }
@media (prefers-reduced-motion: reduce) {
  body::before { animation: none !important; }
}
```

> `min(46%, 720px)` 绝对尺寸上限防止 2K/超宽屏百分比光池拉伸（P2 P2-1）；`--center-wash` 补 4% 冷 wash 保证中央玻璃仍有可折射内容。

### 3.2 `.glass` 四层基元：替换 `src/app.css` L71–92

```css
.glass {
  position: relative;
  isolation: isolate;               /* 防 ::before z-index:3 泄漏到兄弟层（P2 U-14） */
  background-image: var(--fill);
  backdrop-filter: blur(var(--blur)) saturate(var(--sat)) brightness(var(--bri, 1));
  -webkit-backdrop-filter: blur(var(--blur)) saturate(var(--sat)) brightness(var(--bri, 1));
  border-radius: var(--r, var(--r-card));
  box-shadow:
    var(--sh, var(--shadow-card)),
    inset 0 1px 0 var(--spec-top),
    inset 0 -1px 0 var(--spec-bot),
    inset 0 -2px 3px -1px var(--edge-depth);
}
.glass::after {                     /* ② 斜向柔和反光 ≤13%，z=0 位于文字之下 */
  content: ''; position: absolute; inset: 0; border-radius: inherit;
  pointer-events: none; z-index: 0;
  background: linear-gradient(126deg, var(--sheen) 0%, transparent 34%, transparent 82%, rgba(255,255,255,.02) 100%);
}
.glass::before {                    /* ② 135° 单向 1px 镜面 rim */
  content: ''; position: absolute; inset: 0; border-radius: inherit; padding: 1px;
  pointer-events: none; z-index: 3;
  background: var(--rim-grad);
  -webkit-mask: linear-gradient(#000 0 0) content-box, linear-gradient(#000 0 0);
  -webkit-mask-composite: xor; mask-composite: exclude;
}
.glass > * { position: relative; z-index: 1; }

.glass-chrome { --fill: var(--g-chrome); --blur: var(--glass-blur-chrome); --sat: var(--glass-sat-chrome); --sh: var(--shadow-chrome); --r: var(--r-shell); }
.glass-sheet  { --fill: var(--g-sheet);  --blur: var(--glass-blur-sheet);  --sat: var(--glass-sat-sheet);  --sh: var(--shadow-chrome); --r: var(--r-shell); }
.glass-card   { --fill: var(--g-card);   --blur: var(--glass-blur-card);   --sat: var(--glass-sat-card);   --sh: var(--shadow-card);   --r: var(--r-card); }
.glass-pop    { --fill: var(--g-pop);    --blur: var(--glass-blur-pop);    --sat: var(--glass-sat-pop);    --bri: 1.04; --sh: var(--shadow-pop); --r: var(--r-pop); }
.glass-dock   { --fill: var(--g-chrome); --blur: var(--glass-blur-dock);   --sat: var(--glass-sat-dock);   --sh: var(--shadow-chrome); --r: var(--r-card); }
.glass-inset  { background: var(--g-inset); border: 1px solid var(--hairline); border-radius: var(--r-ctrl);
                box-shadow: inset 0 1px 3px rgba(0,0,0,.14), inset 0 0 0 1px rgba(255,255,255,.025); }

/* 兼容别名：src/App.tsx 未引用 .glass-panel，保留以防外部样式依赖 */
.glass-panel { --fill: var(--g-card); --blur: var(--glass-blur-card); --sat: var(--glass-sat-card); --sh: var(--shadow-card); --r: var(--r-card); }
```

**批次 A 零 JSX 桥接**（不修改 `App.tsx` 即可让现有类名获得三层光学）：把上述 `.glass` 及其 `::before/::after/> *` 的选择器改写为
`:is(.glass, .sidebar, .hero, .card, .wx-banner, .wx-dir-bar, .wx-frame, .comp-card, .fj-mod-card, .drawer, .modal, .progress-dock)`，再按类分别赋 `--fill/--blur/--sat/--sh/--r`。批次 B 可改为在 JSX 上显式叠加 `glass glass-card` 等类名，样式更语义化。

### 3.3 L2 与 L3 平级：消除嵌套 `backdrop-filter`（P1 U-05 / P2 P1-1）

**优先方案（与 P2 §2.3 一致，需 1 行 JSX）**：在 `src/App.tsx` 的 `.content` 内、`main` 之前插入 `<div className="content-backdrop" aria-hidden="true" />`；`.content-backdrop` 与 `.main` 是兄弟，故 `.hero`/`.card` **不是** L2 的后代，二者都直接采样 L0 光池：

```css
.content {                          /* 替换 app.css L174–185 */
  flex: 1; min-width: 0; height: 100%;
  position: relative; overflow: hidden;   /* overflow-y:auto 移到 .main，L2 永不滚动 */
  border-radius: var(--r-shell);
  box-shadow: var(--shadow-chrome), var(--glass-inner-edge);
}
.content-backdrop {                 /* L2 独立静态背景层 */
  position: absolute; inset: 0; z-index: 0; pointer-events: none;
  contain: strict;
  border-radius: inherit;
  background-image: var(--g-sheet);
  backdrop-filter: blur(var(--glass-blur-sheet)) saturate(var(--glass-sat-sheet));
  -webkit-backdrop-filter: blur(var(--glass-blur-sheet)) saturate(var(--glass-sat-sheet));
}
.main {                             /* 替换 app.css L186 */
  position: relative; z-index: 1;
  width: 100%; max-width: none; margin: 0; padding: 22px 24px 76px;
  overflow-y: auto; overscroll-behavior: contain;
  contain: layout paint style;
}
@media (min-width: 1920px) { .main-inner { max-width: 1440px; margin-inline: auto; } }
@media (max-width: 1279px), (max-height: 779px) {   /* P2 §4.1/§4.3 紧凑档 */
  .main { padding: 18px 18px 64px; }
  .task { padding: 9px 12px; }
  .task-thumb, .task-thumb-ph { width: 32px; height: 42px; }
  .task-path { display: none; }
  .card { min-height: 340px; height: auto; }        /* 修 1280×720 的 386px 溢出裁切 */
  .card-body { overflow: visible; }
}
```

**纯 CSS 等效（批次 A 零 JSX 首选）**：`.content::before` 设为与 `.content-backdrop` 完全相同的声明。因 `.content` 自身不滚动，`::before` 静止且是 `.main` 的兄弟（伪元素不可能成为 L3 卡片的祖先），同样消除嵌套 backdrop root；批次 B 再替换为显式 div 以便 `contain:strict` 调试。

### 3.4 L4 弹窗单层透射（P0-4 / P2 §1.6）

```css
/* 替换 app.css L792–807：删除遮罩模糊与 .modal 额外 66%/64% 衬底层 */
.modal-mask {
  position: fixed; inset: 0; z-index: 80;
  display: grid; place-items: center; padding: 20px;
  background: linear-gradient(90deg, transparent 0%, rgba(6, 9, 16, .24) 18%, rgba(6, 9, 16, .34) 100%);
  /* 删除 blur(10px)；视觉左透明渐深，但点击捕获覆盖全屏 */
}
[data-theme='light'] .modal-mask {
  background: linear-gradient(90deg, transparent 0%, rgba(26, 40, 68, .08) 18%, rgba(26, 40, 68, .14) 100%);
}
.modal {
  /* 删除原 L800 background-image 中 linear-gradient(var(--glass-fill-strong), ...) 与 var(--glass-rim) 叠加 */
  /* 仅由 .glass-pop 的 var(--g-pop) 提供单层 40% 局部衬底 + 36/34px 模糊 + 1px rim */
}
.drawer-mask {                      /* 替换 L675–679：同样去遮罩模糊 */
  position: fixed; inset: 0; z-index: 50;
  background: rgba(12, 18, 30, .34);
  display: flex; justify-content: flex-end;
}
.drawer { /* 复用 .glass-pop：36/34px + 单层 40%，绝不叠加额外实底 */ }
```

透射核算：深 `(1-.94)·(1-.40)=3.60%` ~ `(1-.88)·(1-.40)=7.20%`；浅 `(1-.95)·(1-.40)=3.00%` ~ `(1-.89)·(1-.40)=6.60%`。配合 2.3 的文字色与局部衬底，弹窗正文 `--ink` 11.15–15.33:1、`--muted` 6.10–6.36:1、徽章 ≥5.44:1。

### 3.5 徽章局部衬底与「已取消」中性语义（P0-3 / P1-5）

```css
/* 替换 app.css L380–385、L436–438、L616–619、L651–658；仅覆盖徽章自身 ~20×60px */
.task-state, .badge, .hist-plat, .comp-tag {
  display: inline-flex; align-items: center; gap: 4px;
  padding: 3px 9px; border-radius: var(--r-chip);
  font-size: 11px; font-weight: 600; line-height: 1.5;
  color: var(--badge-tone, var(--accent));
  background-color: var(--badge-bg, var(--accent-bg));
  background-image: var(--badge-scrim);      /* 深 42% 暗 / 浅 78% 白，局部 */
  border: 1px solid var(--hairline-2);
}
.task-state { --badge-tone: var(--accent-ink); --badge-bg: var(--accent-bg); }
[data-theme='light'] .task-state { --badge-tone: var(--accent); }
.task-state[data-status='completed'], .badge.good, .hist-plat.good { --badge-tone: var(--badge-good); --badge-bg: var(--good-bg); }
.task-state[data-status='failed'],    .badge.bad              { --badge-tone: var(--badge-bad);  --badge-bg: var(--bad-bg); }
.task-state[data-status='warn'],      .badge.warn             { --badge-tone: var(--badge-warn); --badge-bg: var(--warn-bg); }
.task-state[data-status='cancelled'], .badge.neutral          { --badge-tone: var(--neutral);    --badge-bg: var(--g-row); border-color: var(--hairline); }
.task-err, .comp-err, .conv-task-err { color: var(--bad-ink); }  /* [data-theme='light'] 用 --bad:#9e2d2d */
[data-theme='light'] .task-err,
[data-theme='light'] .comp-err,
[data-theme='light'] .conv-task-err { color: var(--bad); }
```

**关键**：`app.css` L438 原 `.task-state[data-status='failed'], .task-state[data-status='cancelled']` 合并红色必须拆开；「已取消」用 `--neutral` + `×` 图标 +「重新开始」，与「失败」红色「重试」、「已完成」绿色三者互斥。

### 3.6 逐行模糊清零、粗描边撤销、按钮与焦点（P0/P1）

```css
/* 1) 撤销 app.css L949–969 整段 !important 粗描边与高可视度覆盖 */
/* 删除：.card,.hero,.progress-dock,.modal,.side { border:1px solid var(--line)!important }
         .side-item[data-active='true'] { border:1.5px solid var(--select-ring)!important }
         .hist-stat,.format-row,.conv-task,.fj-mod-card,.search-bar { border:1.5px solid var(--control-border)!important }
         ... [data-selected]/[data-active] 的 2px solid --select-ring !important */
/* 改为：1px 方向性 rim + 选中态 --accent-bg + inset 0 0 0 1px var(--accent-line) */
.side-item { position: relative; }            /* 修 U-04/P1-6：side-item.active::before 指示条不再纵贯侧栏 */
.side-item[data-active='true'] {
  color: var(--accent); font-weight: 640;
  background: var(--accent-bg);
  box-shadow: inset 0 1px 0 var(--spec-top), inset 0 0 0 1px var(--accent-line);
}
.side-item[data-active='true']::before { left: 2px; top: 10px; bottom: 10px; width: 2px; }

/* 2) L836 / L887 / L907 及全部逐行元素：删 backdrop-filter 与独立 box-shadow */
.format-row, .task, .conv-task, .vt-cfg-col, .wx-rec-card, .hist-stat, .data-table th {
  background-color: var(--g-row);
  border: 1px solid var(--hairline);
  /* 无 backdrop-filter，无独立 box-shadow */
}
.format-row[data-selected='true'], .hist-stat[data-active='true'], .fj-mod-card[data-active='true'] {
  background-color: var(--accent-bg);
  box-shadow: inset 0 0 0 1px var(--accent-line);
}

/* 3) 按钮：去扫光，P0-1 文字与渐变 */
.btn {
  background: var(--accent-solid);
  color: var(--btn-ink);                      /* 深 #0d1017 / 浅 #fff */
  box-shadow: inset 0 1px 0 rgba(255,255,255,.42), inset 0 -1px 0 rgba(0,0,0,.14), 0 8px 18px -10px color-mix(in srgb, var(--brand-blue) 75%, transparent);
}
.btn::after { display: none; }                /* 删除 app.css L236–242 斜向扫光 */
.btn-ghost { border: 1px solid var(--hairline-2); background: var(--g-row); color: var(--ink); }
.btn-ghost:hover:not(:disabled) { border-color: var(--accent-line); color: var(--accent); }

/* 4) 8 态 + 全局双层焦点环（P2 §3.1/§3.3） */
:focus-visible {
  outline: 2px solid var(--accent-ink);
  outline-offset: 2px;
  box-shadow: 0 0 0 4px var(--focus-halo), inset 0 1px 0 var(--spec-top);
}
.glass:hover { --spec-top: color-mix(in srgb, var(--spec-top) 92%, #fff); } /* 悬停仅调高光，不整卡上浮 */
.glass:active { filter: brightness(.96); }
.glass:disabled, [aria-disabled='true'] { opacity: .46; cursor: not-allowed; }
/* 禁用态保留 60% rim 与厚度内影，不加 hover 高光；加载骨架用 --g-row 静态块，禁扫光 */
```

### 3.7 进度条 transform 化配套 CSS

```css
/* 替换 app.css L439–441（.bar / .bar > i） */
.bar { height: 4.5px; border-radius: 99px; background: var(--track); overflow: hidden; margin: 10px 0 7px; }
.bar > i {
  display: block; width: 100%; height: 100%; border-radius: 99px;
  transform-origin: left center;
  transform: scaleX(0);
  background: linear-gradient(90deg, color-mix(in srgb, var(--brand-blue) 70%, transparent), var(--brand-blue));
  transition: transform .25s linear;           /* 合成器完成，不触发布局与重绘 */
}
.task[data-status='completed'] .bar > i { background: var(--good); }
```

---

## 4. React 侧必要改动与分界

### 4.1 纯 CSS 与 React 逻辑分界

| 分界 | 内容 | 说明 |
|---|---|---|
| **纯 CSS（批次 A）** | 令牌替换、L0 光池、`.glass` 三层基元、L2 平级背景层（用 `.content::before`）、L4 单层透射、徽章衬底、逐行 blur 清零、粗描边撤销、P0 色值、焦点环、进度条 `scaleX` CSS、`prefers-reduced-motion` | 只动 `src/theme.css`（或替换为新令牌文件）+ `src/app.css`，**零 JSX/TS 改动**，可独立验收 |
| **需 React 逻辑（批次 B）** | ① 交互期暂停漂移 `data-busy`；② 8 处进度条 `width`→`transform:scaleX` + 文本 ≤4Hz 节流；③ 显式 `.content-backdrop` DOM（可选）；④ 焦点管理/Esc/focus trap/`inert`/焦点恢复；⑤ 已取消中性语义与 `×`；⑥ T0/T1/T2 自动降级 + 手动偏好；⑦ `Ctrl/Cmd+K` 快捷键 | 仅触及 `src/App.tsx` 局部与 1 个新增 hook 文件，零业务逻辑变更 |

### 4.2 光池漂移交互期暂停与进度条 transform 化

```tsx
// 示例：src/hooks/useGlassRuntime.ts（批次 B 新增，零外部依赖）
import { useEffect, type CSSProperties } from 'react'

export function pctStyle(p: number): CSSProperties {
  const v = Math.min(100, Math.max(0, p)) / 100
  return { transform: `scaleX(${v})` }
}

export function useGlassRuntime() {
  useEffect(() => {
    const root = document.documentElement
    let idleTimer = 0
    const pause = (ms = 220) => {
      root.dataset.busy = '1'
      window.clearTimeout(idleTimer)
      idleTimer = window.setTimeout(() => { delete root.dataset.busy }, ms)
    }
    const onScroll = (e: Event) => {
      const t = e.target as HTMLElement | null
      if (t?.classList.contains('main') || t?.classList.contains('drawer-body')) pause()
    }
    window.addEventListener('scroll', onScroll, true)
    window.addEventListener('pointerdown', pause, true)
    window.addEventListener('keydown', pause)
    // 任务刷新轮询期间保持暂停：与 App.tsx L289–295 的 1200ms setInterval 协同
    const poll = window.setInterval(() => pause(600), 1200)
    return () => {
      window.clearTimeout(idleTimer)
      window.clearInterval(poll)
      window.removeEventListener('scroll', onScroll, true)
      window.removeEventListener('pointerdown', pause, true)
      window.removeEventListener('keydown', pause)
      delete root.dataset.busy
    }
  }, [])
}
```

**进度条 8 处精确替换**（`src/App.tsx` 实际行号，均为 `style={{ width: ... }}`）：

| 行号 | 原片段 | 替换为 |
|---:|---|---|
| 1328 | `style={{ width: `${Math.min(100, Math.max(0, t.percent || 0))}%` }}` | `style={pctStyle(t.percent || 0)}` |
| 1462 | `style={{ width: `${Math.min(100, Math.max(3, c.progress || 3))}%` }}` | `style={pctStyle(c.progress || 3)}` |
| 1655 | `style={{ width: `${Math.min(100, Math.max(0, t.percent || 0))}%` }}` | `style={pctStyle(t.percent || 0)}` |
| 1863 | `style={{ width: `${Math.min(100, Math.max(3, c.progress || 3))}%` }}` | `style={pctStyle(c.progress || 3)}` |
| 2090 | `style={{ width: `${Math.min(100, Math.max(0, t.percent || 0))}%` }}` | `style={pctStyle(t.percent || 0)}` |
| 2501 | `style={{ width: `${Math.min(100, Math.max(0, t.percent || 0))}%` }}` | `style={pctStyle(t.percent || 0)}` |
| 2877 | `style={{ width: `${Math.max(2, c.job.pct || 0)}%` }}` | `style={pctStyle(c.job.pct || 0)}` |
| 2914 | `style={{ width: `${Math.min(100, Math.max(0, prog))}%` }}` | `style={pctStyle(prog)}` |

文本/百分比更新节流 ≤4 Hz（250 ms）；1 200 ms 任务轮询已低于该频率，解析期 `prog` 若来自高频事件需加 250 ms 节流；同帧多任务更新合并到一次 `requestAnimationFrame` 或 `startTransition`。

### 4.3 T0/T1/T2 自动降级 hook

```tsx
// 追加到 useGlassRuntime.ts；只写 html[data-glass-tier]，CSS 负责降半径，绝不删玻璃
export function useGlassTier() {
  useEffect(() => {
    const root = document.documentElement
    const dpr = window.devicePixelRatio || 1
    const w = window.innerWidth
    const cores = navigator.hardwareConcurrency || 4
    let tier: 0 | 1 | 2 = 0
    if ((w >= 2560 && dpr >= 2) || cores <= 4) tier = 2
    else if ((w >= 1920 && dpr >= 2) || (w >= 2560 && dpr >= 1.5)) tier = 1
    const apply = (t: 0 | 1 | 2) => { root.dataset.glassTier = `t${t}`; tier = t }
    apply(tier)

    let frames = 0, slow = 0, last = performance.now(), lastChange = last
    let raf = 0
    const sample = (now: number) => {
      const dt = now - last; last = now
      frames++
      if (dt > 20.8) slow++                                // 帧间隔 >20.8ms 即 <48fps
      if (frames >= 120) {
        const slowRatio = slow / frames
        if (now - lastChange > 5000) {                     // 5s 滞回防抖
          if (slowRatio > 0.25 && tier < 2) { apply((tier + 1) as 1 | 2); lastChange = now }
          else if (slowRatio < 0.05 && tier > 0) { apply((tier - 1) as 0 | 1); lastChange = now }
        }
        frames = 0; slow = 0
      }
      raf = requestAnimationFrame(sample)
    }
    raf = requestAnimationFrame(sample)
    return () => cancelAnimationFrame(raf)
  }, [])
}
```

> 注：`tsconfig.json` 开启 `noUnusedLocals` / `noUnusedParameters`，上述示例无未使用变量；偏好设置手动覆盖值写入 `localStorage('shiying.glassTier')`，优先于自动判定；连续 300 帧 ≥57fps 可回升一档（对应 `slowRatio < 0.05` 连续 2–3 个 120 帧窗口）。

### 4.4 焦点管理、Esc 与「已取消」语义

`src/App.tsx` L302 目前仅 `if (e.key === 'Escape') setSettingsOpen(false)`；`ClearModal`（L75–100）、`vtEditTask` 模态（L3018）、设置抽屉（L2919）无 focus trap 与 `inert`。统一契约：

```tsx
// 焦点管理 hook（示例，配合 html[data-busy='1'] 暂停漂移）
// import { useEffect, useRef } from 'react'
export function useDialogFocus(open: boolean, onClose: () => void, preferCancel = false) {
  const triggerRef = useRef<HTMLElement | null>(null)
  useEffect(() => {
    if (!open) return
    const root = document.documentElement
    triggerRef.current = document.activeElement as HTMLElement | null
    root.dataset.busy = '1'
    const shell = document.querySelector('.shell') as HTMLElement | null
    shell?.setAttribute('inert', '')
    const dialog = document.querySelector('[role="dialog"][aria-modal="true"]') as HTMLElement | null
    const focusables = () => Array.from(dialog?.querySelectorAll<HTMLElement>(
      'button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
    ) ?? [])
    const first = focusables()[0]
    const cancelBtn = focusables().find((el) => el.textContent?.trim() === '取消')
    ;(preferCancel ? cancelBtn ?? first : first)?.focus()
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') { e.preventDefault(); onClose(); return }
      if (e.key !== 'Tab') return
      const list = focusables(); if (!list.length) return
      const i = list.indexOf(document.activeElement as HTMLElement)
      if (e.shiftKey && i <= 0) { e.preventDefault(); list[list.length - 1].focus() }
      else if (!e.shiftKey && i === list.length - 1) { e.preventDefault(); list[0].focus() }
    }
    window.addEventListener('keydown', onKey)
    return () => {
      window.removeEventListener('keydown', onKey)
      shell?.removeAttribute('inert')
      delete root.dataset.busy
      triggerRef.current?.focus()
    }
  }, [open, onClose, preferCancel])
}
```

「已取消」语义：`App.tsx` L1325 已有 `t.status === 'cancelled' ? '已取消' : '失败'`，但 L438 样式把两者合并为红色且无 `×`；L1454/L1652/L1871/L2087/L2498 的三元把 `cancelled` 一律落入「失败」分支。落地时：

```tsx
const STATUS_TEXT = { running: '下载中', completed: '已完成', failed: '失败', cancelled: '已取消' } as const
// L1325 示例：以 data-status + 图标表达，不单靠颜色
<span className="task-state" data-status={t.status}>
  {t.status === 'cancelled' ? '× 已取消' : (STATUS_TEXT[t.status as keyof typeof STATUS_TEXT] ?? '失败')}
</span>
// L1329–1336 task-meta 内追加：cancelled 显示「重新开始」而非「重试」
{t.status === 'cancelled' && <button className="link-btn" onClick={() => restart(t.id)}>重新开始</button>}
// L2086 / L2497 三元补分支：t.status === 'cancelled' ? 'cancelled' : 'failed'
```

所有内联 `<svg>` / `<use>` 实例补 `aria-hidden="true" focusable="false"`；`ClearModal` L82 补 `aria-labelledby` 指向 L83 `<h3>` id；危险确认弹窗默认聚焦「取消」且 `closeOnBackdrop=false`。

---

## 5. 性能、构建与验证

### 5.1 体积/CWV 预期（对比实测构建基线）

| 产物 | 当前基线 | 落地预期 | 增量 | 说明 |
|---|---:|---:|---:|---|
| `dist/app/index-*.css` | 53 104 B | **70–74 KB** | +17–21 KB（约 +32–40%；gzip 约 +2.5–3.5 KB） | 新令牌文件 19 013 B 替代 theme.css 4 416 B（+14 597 B，大量来源注释 gzip 后近零成本）；app.css 净 +3.5–5.5 KB（新增基元/平级层/徽章/焦点，抵消删除噪点/逐行 blur/粗描边覆盖） |
| `dist/app/index-*.js` | 362 452 B | **364–366 KB** | +1.5–3.5 KB（<1%） | 仅 `useGlassRuntime` / `useGlassTier` / `useDialogFocus` |
| `dist/app/geist-*.woff2` ×5 | 76 420 B | 76 420 B | **0 B** | 字体栈不变，零新增字体请求 |
| `dist/index.html` | 1 131 B | 1 131 B | 0 B | 不改 HTML |
| 外部依赖 | 0 新增 | 0 新增 | **0** | 纯 CSS + 原生 React/DOM API |

**CWV 预期**：LCP 不受影响（光池改纯 CSS 径向渐变、移除全屏 `filter: blur()` 与 SVG feTurbulence，首帧合成更轻）；INP 改善（进度条 `scaleX()` 合成器化、逐行 blur 清零、L2/L3 解耦、交互期暂停漂移，滚动与刷新期不再每帧重采样全部玻璃）；CLS 不变（`min-height` 替代固定 `height` 后反而消除 1280×720 裁切）。GPU 内存预期从「30s 全程重模糊 + 29 条 blur 声明」降至 ≤6 合成层，满足 <250 MB 门槛。

### 5.2 有效模糊面积预算（按 P2 §2.1 公式复算）

`A_eff ≈ (w+4r)(h+4r)`，`B = Σ A_eff × DPR² / 1e6`（仅统计本帧重模糊元素）。

| 场景 | T0 (32/16/22/36) | T1 (22/12/16/26) | T2 (16/8/12/18) | 判定 |
|---|---:|---:|---:|---|
| 1440×900 @DPR2 静态全量 | **11.35 MPx**（P2 保守值 11.95） | 10.30 MPx | 9.59 MPx | 贴住 ≤12 目标；漂移暂停后静态缓存，**静止帧 B≈0** |
| 1440×900 @DPR2 滚动（L2 缓存 + L3 重算） | ≈3.70 MPx/帧 | ≈3.35 MPx/帧 | ≈3.12 MPx/帧 | 充裕（58–60 fps） |
| 1440×900 @DPR2 多任务刷新（4Hz，仅 L3 卡片） | ≈1.22 MPx/次 | ≈1.12 MPx/次 | ≈1.05 MPx/次 | `scaleX` 合成器化，无 layout |
| 2560×1440 @DPR2（主区限宽 1440，静态全量） | **23.07 MPx**（P2 未限宽保守值 ≈34） | 21.59 MPx | 20.58 MPx | 强制 T1/T2 + 暂停漂移；静态 L2 `contain:strict` 缓存后滚动仅 ≈3.1–3.6 MPx |

> 半径下降本身仅带来 ~9–15% 面积收益，真正的帧率收益来自**漂移暂停（消除 717 MPx/s 的全屏重采样）+ 嵌套解耦 + 逐行清零 + scaleX**。

### 5.3 构建与本地窗口命令（来自 `package.json` / `launch.cjs` 实际脚本）

```bash
# 1) 类型检查（tsconfig: noEmit, strict, noUnusedLocals, noUnusedParameters）
npx tsc -b

# 2) 生产构建（内部执行 tsc -b && vite build，npm 自动触发 postbuild 拷贝 public/icons 到 dist/icons）
npm run build

# 3) 启动本地生产窗口：server.cjs 以 dist/ 为静态根，端口 8891 并自动打开浏览器
node launch.cjs
# 等价入口：双击「启动拾影集流.bat」（内部 runtime\node.exe launch.cjs）

# 4) 开发热更新（仅前端；API 仍需 8891 后端）
npm run dev            # 访问 http://127.0.0.1:5191

# 5) 格式核验（可选）
npx prettier --check "src/**/*.{ts,tsx,css}" vite.config.ts
```

> `npm run preview` 走 `vite preview --host 127.0.0.1`（默认 4173），可纯视觉看 `dist/`，但 `/api/*` 会失效，性能录制请使用 8891 生产入口。

### 5.4 2.7 验收测量协议与降级档自查项

**录制方法**：Chrome DevTools → Performance → 录制「5 s 匀速滚动 + 5 s 多任务并发刷新 + 1 次弹窗开关」，分别在 **1280×720、1440×900、1920×1080、2560×1440** 四档 × **T0/T1/T2** 下记录。

- **Layers 面板**：`backdrop-filter` 合成层数量 **≤6**；任务/画质/作品/表格/字幕行 **0 个**；记录最大层像素面积。
- **帧率门槛**：中位 **≥55 fps**；每 100 帧掉帧 **≤2**；GPU 内存 **<250 MB**；无长任务 **>50 ms**。
- **降级档自查（每档逐条打勾）**：
  - [ ] blur 半径符合 DPR/档位：T0 32/16/22/36（浅 30/16/20/34），T1 22/12/16/26，T2 16/8/12/18；**任何档位 `backdrop-filter` 均未被移除**
  - [ ] sat 符合 145/130/145/160% → 130/120/130/145% → 120/115/120/130%
  - [ ] 135° 1px rim、顶 1px specular、≤13% 斜向反光、底 2px 厚度内影四要素齐全
  - [ ] 低饱和冷光池单池上限：深 ≤34%、浅 ≤20%；无粉/橙/噪点/扫光
  - [ ] L2 与 L3 不互为祖先/后代；同时 blur 层 ≤6；逐行 0
  - [ ] 交互/滚动/1.2s 轮询/浮层打开期间 `html[data-busy='1']`，光池漂移 `paused`
  - [ ] 弹窗仅 `--g-pop` 单层 40% 衬底；透射深 3.6–7.2% / 浅 3.0–6.6%；正文 ≥4.5:1
  - [ ] 深主按钮文字 `#0d1017`；深/浅 `--muted`、徽章衬底、行内状态色按 2.3 表落地
  - [ ] `.side-item` 左侧 2px 指示条仅覆盖当前项；无 1.5–2px 实心蓝框与 `!important` 覆盖
  - [ ] 进度条全部 `transform:scaleX()`；文本刷新 ≤4 Hz
  - [ ] 「已取消」中性冷灰 + `×` +「重新开始」，与失败红、完成绿互斥
  - [ ] L4 焦点 trap、Esc、背景 `inert`、关闭后焦点恢复；`:focus-visible` 双层环
  - [ ] 1280×720 任务行无静默裁切；正文 ≥12px、元信息 ≥11px；1920/2K 主区限宽 1440px

---

## 6. 分两批落地建议与风险点

### 批次 A：纯 CSS 材质与可读性（推荐先落地、先验收）

1. 用 `docs/theme.liquidglass_2026-12-28_W52.css` 替换 `src/theme.css`（或复制其内容覆盖）。旧变量兼容别名齐全，理论上无需同步改 `app.css` 即可先跑通双主题。
2. 改 `src/app.css`：替换 L16–60 光池（删噪点与全屏 filter）；用 `:is(...)` 桥接 `:is()` 三层光学基元替换 L71–92；L174–186 改 `.content::before` 静态 L2 背景层 + `.main` 滚动；L792–807 删 `.modal` 额外衬底与遮罩模糊；L380–385/L436–438 徽章衬底与 cancelled 拆分；L949–969 整段撤销；L236–242 删扫光；L439–441 进度条改 `transform:scaleX()`；补全局 `:focus-visible`；逐条清零 §1.3 表中 19 条应删 blur 声明。
3. 验收：P0 五项 + L1–L4 分层差异 + 透射 3–7% + 1280×720 不裁切；`npx tsc -b && npm run build` 通过。

### 批次 B：React 运行时与可访问性

1. 新增 `src/hooks/useGlassRuntime.ts`（`useGlassRuntime` / `useGlassTier` / `useDialogFocus` / `pctStyle`），在 `App.tsx` 顶部调用；`useEffect` 主题同步（L228–231）旁补 `localStorage('shiying.glassTier')` 手动偏好。
2. `App.tsx` 8 处进度条替换 `pctStyle`，L289–295 轮询内嵌漂移暂停；`.content` 首个子元素换显式 `<div className="content-backdrop" aria-hidden="true" />`（可选，等价 `.content::before`）。
3. 浮层统一 `useDialogFocus`：L302 Esc 扩展至 `ClearModal`（L75–100）、`vtEditTask`（L3018）、抽屉（L2919）；`ClearModal` L82 补 `aria-labelledby`，危险确认默认聚焦「取消」且禁外点关闭。
4. 状态语义：L438 样式已拆，L1325/L1454/L1652/L1871/L2087/L2498 文案与 `data-status` 补 `cancelled` 分支 + `×` +「重新开始」；L302 附近补 `Ctrl/Cmd+K` 搜索聚焦。
5. 验收：按 5.4 协议录制四档 × T0/T1/T2 帧率与 Layers，回填实测附表。

### 风险点与防护

| 风险 | 触发 | 防护 |
|---|---|---|
| **旧变量别名漏映射** | `app.css` 大量使用 `--glass-fill` / `--glass-blur` / `--glass-rim` 等 | 新令牌文件已提供完整兼容别名；落地前用 `rg -o 'var\(--[a-z0-9-]+\)' src/app.css \| sort -u` 与新文件变量集做差集核验 |
| **主题挂载点错配** | `--bg` / 光池需随 `html[data-theme]` 切换 | `App.tsx` L229 写 `documentElement.dataset.theme`，新令牌定义在 `:root, [data-theme='light']` 与 `[data-theme='dark']`，勿改成 `body` 选择器 |
| **L949–969 `!important` 残留** | 任一粗描边覆盖未删，会盖掉 1px rim 与 `--accent-line` | 整段撤销并全局检索 `!important`，仅允许 `prefers-reduced-motion` 一处 |
| **嵌套 backdrop root 未真正消除** | 给 `.main` 或 `.url-bar`/`.model-select` 保留 blur | `.content` 不滚动、`.main` 无 blur、L3 内控件只用 `--g-inset` 纯色底；Layers 面板复核 ≤6 层 |
| **L4 去衬底后对比度回退** | 底层进度条/高亮光池正好在弹窗后 | 按 2.3 的 P0 文字色同步落地，必要时对弹窗文字区再叠 20% 局部实底（不删 36px 模糊与亮 rim），并重跑 P2 §1.1 合成公式 |
| **T2 L2 fill +4%** | 2K@DPR2 按 P2 §2.4 提亮/加深 L2 | 仅局部覆盖 `.content-backdrop`，不全局改令牌；改后按 P2 §1.5 复核 `--muted` 与徽章对比度 |
| **`mask-composite` / `isolation` 兼容** | Chromium/WebKit 伪元素 rim 泄漏或缺失 | 同时写 `-webkit-mask-composite: xor; mask-composite: exclude`；`.glass { isolation: isolate }`；焦点环用 `outline` 绘制在盒外 |
| **禁止常驻 `will-change`** | 给 `.glass` 加 `will-change: backdrop-filter` 会预分配大 readback 缓冲 | 仅 `body::before` 常驻 `will-change:transform`；弹窗/抽屉仅入场期 `.is-entering` 加 `will-change: transform, opacity`，`animationend` 移除 |
| **进度条 width/transform 混用** | 只改 JSX 未改 `.bar > i` CSS 会导致 `scaleX(0)` 隐藏进度 | 3.7 CSS 与 4.2 的 8 处 JSX 必须同批替换 |
| **TypeScript 严格模式** | `noUnusedLocals`/`noUnusedParameters` 报未用变量 | 4.3 hook 中 `slow`/`fast` 计数器须实际用于升降档判定或删除；`npx tsc -b` 零错误方可构建 |

---

> **落地验收总原则（P2 §6）**：先看玻璃还在不在（透射、分层模糊、1px 方向性 rim、厚度内影、低饱和光池五项齐全），再看文字是否读得清（≥4.5:1），最后看滚动与任务刷新是否顺（≥55 fps）——三者不互相以牺牲对方为代价。
