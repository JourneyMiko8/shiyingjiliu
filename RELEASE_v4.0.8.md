# 拾影 · 集流 v4.0.8 发布说明

> 发布日期：2026-12-30（W53） · 版本号与 `server.cjs` / `package.json` / `README.md` 同步

## 一、交付物

| 文件 | 大小（字节） | MD5 | 说明 |
| --- | --- | --- | --- |
| `拾影集流_v4.0.8_安装版_2026-12-30_W53.exe` | 1,091,467,510 | `45aab5e2390d968d304e254ecdd8a02b` | Inno Setup 安装版，推荐新电脑使用，开箱即用 |
| `拾影集流_v4.0.8_绿色版_2026-12-30_W53.zip` | 1,242,301,237 | `4f24d54e73fcbe816b500d15b64c81bf` | 解压即用的绿色版，内置模型与运行时 |

两个成品均保存在本地 `D:\WorkBuddy\视频下载\`；95 MiB 分卷及合并说明位于 `D:\WorkBuddy\视频下载\分卷_v4.0.8\`。

## 二、v4.0.8 一次性解决的问题

1. **视频号下载证书**：`server.cjs` 启动时通过 `certutil -user -addstore Root` 自动安装 `SunnyRoot.cer` 到当前用户根证书存储，免管理员、幂等，解决新电脑反复提示证书不受信任。
2. **小红书解析**：`backend/guanliu.py` 增加三级兜底（登录中转页 `redirectPath` 解码 → 接口捕获 → CDP 真实浏览器导航重试），解决 xsec_token 失效导致的解析失败。
3. **口播转写一致性**：`backend/caption.py` 以时长为最强校验信号（>1s 且偏差 >22% 才拒），体积仅作无时长时的辅助佐证。
4. **抖音登录态与全量采集**：`bench_node.cjs` 检测到 `sessionid` 即自动保存并同步订阅 Cookie，采集改为接口捕获为主 + DOM 兜底，点赞/评论/收藏/转发四项统计齐全，旧条目自动回填；备注为空时自动填作者昵称。
5. **打包卫生**：运行时数据（`records.db*`、`cookies`、浏览器 profile、下载记录、日志、模型缓存）不进安装包；安装版与绿色版均内置完整 `bench_node.cjs` 与证书。

## 三、把安装包挂到 GitHub Release

GitHub 普通 Git 仓库单文件上限 100 MB，1.04 GB 安装包**不能作为仓库文件提交**，正确做法是作为 **Release 附件**上传（单附件上限 2 GB）：

1. 打开本仓库页面 → 右侧 **Releases** → **Draft a new release**；
2. Tag 填 `v4.0.8`，标题填 `拾影 · 集流 v4.0.8`，正文可粘贴本文件第一、二节；
3. 在 **Attach binaries by dropping them here** 区域拖入：
   - `D:\WorkBuddy\视频下载\拾影集流_v4.0.8_安装版_2026-12-30_W53.exe`
   - （可选）`D:\WorkBuddy\视频下载\拾影集流_v4.0.8_绿色版_2026-12-30_W53.zip`
4. 点 **Publish release**，即可获得免登录的直链供他人下载。

> 若网络上传中断，改用分卷上传：`D:\WorkBuddy\视频下载\分卷_v4.0.8\` 中 95 MiB 分卷（安装版 11 个 `.bin`、绿色版 13 个 `.zip`），配合 `v4.0.8分卷合并说明.txt` 中的 `copy /b` 命令与 MD5 校验。

## 四、源码仓库结构（纯源码，不含运行数据）

```
README.md                 产品说明与使用手册
RELEASE_v4.0.8.md         本文件
.gitignore                忽略运行数据 / 模型 / 构建产物 / 大文件
package.json              前端与 Electron/Node 启动依赖
server.cjs                Node 主服务（端口隔离、证书自动安装、版本定义）
launch.cjs                启动入口
bench_node.cjs            浏览器登录态管理（扫码/手动过验证/Cookie 同步）
backend/                  Python 业务引擎（下载、转写、翻译、剪辑、对标、视频号）
src/                      React + TypeScript 前端界面
tools/                    构建辅助脚本
docs/*.md                 使用手册、架构说明、视觉与交互规范
.build/installer/*.iss    Inno Setup 安装版打包脚本
```

`data/`、`runtime/`、`components/`、`engine/`、`build/`、`_internal/`、`node_modules/`、`dist/` 与根目录 `*.exe` / `*.zip` 均由 `.gitignore` 排除，不进入源码仓库；这些是打包时由构建脚本注入的运行时与模型文件。
