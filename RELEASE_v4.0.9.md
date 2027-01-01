# 拾影 · 集流 v4.0.9 发布说明

> 发布日期：2027-01-01（W53） · 纯净分发版 · 版本号与 `server.cjs` / `package.json` / 打包脚本同步

## 一、交付物

| 文件 | 大小（字节） | MD5 | 说明 |
| --- | --- | --- | --- |
| `拾影集流_v4.0.9_安装版_2027-01-01_W53.exe` | 1,091,356,956 | `ec7e265a8bf426117a9d36cbe2f927c9` | Inno Setup 安装版，推荐新电脑使用，开箱即用 |
| `拾影集流_v4.0.9_绿色版_2027-01-01_W53.zip` | 1,238,457,640 | `103a4b246c15bd17e8124f8b341a4742` | 解压即用的绿色版，内置模型与运行时 |

两个成品均保存在本地 `D:\WorkBuddy\视频下载\`。

## 二、纯净分发校验（零本机痕迹）

两个成品均通过逐文件名称 + 内容全量扫描，确认不含：

- 本机下载文件、粘贴链接历史、文案记录、素材与字幕（`data/` 为空目录）
- Cookie、登录态 token、浏览器 profile、监听记录库（`records.db*`）、`wx-pairs.json`
- 运行日志（`wx-dl.log` / `server-error.log` / `wx-engine.log`）、favicon 缓存（`favicons.db`）
- 设备指纹（`machine_id` / `hardware_fingerprint.json`）
- pip 启动脚本中硬编码的本机 Python 绝对路径（`runtime/Scripts`、`runtime/py/Scripts` 整目录排除）
- 含本机路径或示例短链的开发方案文档（`docs/` 仅保留「使用手册.md」「架构说明.md」）

引擎默认配置换为干净的 `config_clean.yaml`（保留调优参数，去掉本机 `machine_id` 与乱码注释），MITM 根证书 `SunnyRoot.cer` 仍随包内置。

## 三、v4.0.9 修复

1. **视频号一次性密钥配对失效**：`wx_channel` 每约 60 秒刷新 `video_url` 但不同步 `decrypt_key`。`backend/wx_dl.py` 新增 `_BAD_PAIRS` 探测失败缓存、同对象内取 key、`sync_pairs()` 去重与 stale 标记、`candidates()` 过滤失效组合；`backend/caption.py` 文案路径先用 32 字节 Range 探测筛选再整包下载，全失败时重扫一次并给出准确提示「链接与一次性密钥已过期，请在微信重新播放该视频后立即提取」，不再误导为「解密后文件头校验失败」。
2. **界面精简**：移除平台筛选后的空态平台名与「可在上方平台栏切换「全部」查看其他平台」提示句。
3. 沿用 v4.0.8 开箱即用能力：证书自动安装、口播时长强信号校验、小红书三级兜底、抖音全量翻页采集与登录态自动保存。

## 四、GitHub Release 下载地址

发布页：https://github.com/JourneyMiko8/shiyingjiliu/releases/tag/v4.0.9

| 附件 | 大小（字节） | MD5 | 直链 |
| --- | --- | --- | --- |
| `ShiyingJiliu_v4.0.9_Setup_2027-01-01_W53.exe`（安装版） | 1,091,356,956 | `ec7e265a8bf426117a9d36cbe2f927c9` | [下载安装版](https://github.com/JourneyMiko8/shiyingjiliu/releases/download/v4.0.9/ShiyingJiliu_v4.0.9_Setup_2027-01-01_W53.exe) |
| `ShiyingJiliu_v4.0.9_Portable_2027-01-01_W53.zip`（绿色版） | 1,238,457,640 | `103a4b246c15bd17e8124f8b341a4742` | [下载绿色版](https://github.com/JourneyMiko8/shiyingjiliu/releases/download/v4.0.9/ShiyingJiliu_v4.0.9_Portable_2027-01-01_W53.zip) |

> 普通 Git 仓库单文件上限 100 MB，因此大成品作为 Release 附件提供（单附件上限 2 GB）。v4.0.8 旧附件已下架，避免其中的本机构建路径与设备标识被分发。
