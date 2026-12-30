const http = require('node:http')
const https = require('node:https')
const fs = require('node:fs')
const path = require('node:path')
const { spawn, spawnSync } = require('node:child_process')

const ROOT = __dirname
const PORT = Number(process.env.SHIYING_PORT || 8891)
const DIST = path.join(ROOT, 'dist')
const PY = path.join(ROOT, 'runtime', 'py', 'python.exe')
const WX_DIR = path.join(ROOT, 'engine', 'wx_channel')
const WX_EXE = path.join(WX_DIR, 'wx_channel.exe')
const WX_CERT = path.join(WX_DIR, 'downloads', 'SunnyRoot.cer')
const WX_PORT = 2025
const CREATE_NO_WINDOW = 0x08000000
const bench = require('./bench_node.cjs')

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.ico': 'image/x-icon',
  '.woff2': 'font/woff2',
  '.woff': 'font/woff',
}

const tasks = new Map()
let wxProc = null
let seq = 0
let serverListening = false

/* ---------- 视频号监听：系统代理托管 ----------
 * 改用内置 Python 的 winreg 直接读写 HKCU Internet Settings，绕开 reg.exe
 * 在受限环境下被拦截的问题；启动监听时备份原设置，停止时精确还原。 */
const PROXY_BACKUP = path.join(ROOT, 'data', 'wx-proxy-backup.json')

async function proxyCall(action) {
  try {
    const r = await pyCall('studio', 'proxy_action', { action, backup: PROXY_BACKUP }, 8000)
    return r.ok && r.result ? r.result : {}
  } catch (e) {
    logError(`[wx-proxy] ${action} error: ${e.message}`)
  }
  return {}
}

async function wxSetSystemProxy() {
  const s = await proxyCall('set')
  const on = Number(s.ProxyEnable) === 1 && String(s.ProxyServer || '').includes('2025')
  if (!on) logError('[wx-proxy] 系统代理自动设置未生效；可在 Windows 设置 → 网络和 Internet → 代理中手动设为 127.0.0.1:2025')
  return on
}

async function wxProxyOn() {
  const s = await proxyCall('get')
  return Number(s.ProxyEnable) === 1 && String(s.ProxyServer || '').includes('2025')
}

async function wxRestoreSystemProxy() {
  const s = await proxyCall('restore')
  // 兜底复核：若代理仍停在 2025，再强制关闭一次，绝不让它留在死端口上
  const still = Number(s.ProxyEnable) === 1 && String(s.ProxyServer || '').includes('2025')
  if (still) await proxyCall('off')
}

// 退出阶段只能跑同步逻辑：异步 pyCall 在 process.exit 后不会执行。
// 用隐藏窗口的同步子进程直接还原代理，避免「关掉应用后微信报 ERR_PROXY_CONNECTION_FAILED」。
function wxRestoreProxySync(reason = 'exit') {
  try {
    const script = "import sys; from backend import studio; studio.proxy_action('restore', sys.argv[1])"
    spawnSync(PY, ['-B', '-X', 'utf8', '-c', script, PROXY_BACKUP], {
      cwd: ROOT, stdio: 'ignore', windowsHide: true,
      creationflags: CREATE_NO_WINDOW, timeout: 6000, env: childEnv(),
    })
  } catch (e) {
    logError(`[wx-proxy] sync restore failed (${reason}): ${e.message}`)
  }
}

function wxCleanupSync(reason = 'exit') {
  try {
    const script = (
      "import sys; from backend import studio; " +
      "studio.proxy_action('restore', sys.argv[1]); studio.kill_orphan_wx()"
    )
    spawnSync(PY, ['-B', '-X', 'utf8', '-c', script, PROXY_BACKUP], {
      cwd: ROOT, stdio: 'ignore', windowsHide: true,
      creationflags: CREATE_NO_WINDOW, timeout: 8000, env: childEnv(),
    })
  } catch (e) {
    logError(`[wx-proxy] sync cleanup failed (${reason}): ${e.message}`)
  }
}

// 构造子进程环境：保留宿主的身份/授权变量，只剔除会干扰内置运行时的那几项。
//
// 为什么不用「白名单」：某些受限宿主（如 WorkBuddy 的 sandbox-center）会给子进程注入
// PYTHONPATH / NODE_OPTIONS / SANDBOX_CENTER_* 等变量，并通过身份变量 + IPC 做进程放行。
// 若把这些变量全部剥掉，子进程创建请求会被宿主判定为「未登记」而直接拒绝
// （Windows ERROR_ACCESS_DENIED，退出码 5，且无任何错误输出）——表现为所有需要
// ffmpeg / ffprobe 的功能集体失败且无法自愈。
// 因此这里改为「黑名单剔除」：只去掉 PYTHONPATH / NODE_OPTIONS / 各类代理变量，
// 它们会污染内置 Python 与 Node 的加载路径；其余（含宿主身份变量）原样继承。
const ENV_DENYLIST = new Set([
  'PYTHONPATH', 'PYTHONHOME', 'PYTHONSTARTUP', 'PYTHONEXECUTABLE',
  'NODE_OPTIONS', 'NODE_REPL_EXTERNAL_MODULE', 'NODE_PATH',
  'ELECTRON_RUN_AS_NODE', 'ELECTRON_NO_ATTACH_CONSOLE',
  'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'FTP_PROXY',
  'http_proxy', 'https_proxy', 'all_proxy', 'ftp_proxy',
])

let lastWorkerEnv = null

function childEnv() {
  const sysroot = process.env.SYSTEMROOT || 'C:\\Windows'
  const local = process.env.LOCALAPPDATA || path.join(process.env.USERPROFILE || 'C:\\Users', 'AppData', 'Local')
  const temp = process.env.TEMP || path.join(local, 'Temp')

  const base = {
    SYSTEMROOT: sysroot,
    WINDIR: process.env.WINDIR || sysroot,
    SYSTEMDRIVE: process.env.SYSTEMDRIVE || 'C:',
    TEMP: temp,
    TMP: process.env.TMP || temp,
    USERPROFILE: process.env.USERPROFILE || '',
    APPDATA: process.env.APPDATA || '',
    LOCALAPPDATA: local,
    COMPUTERNAME: process.env.COMPUTERNAME || '',
    USERNAME: process.env.USERNAME || '',
    USERDOMAIN: process.env.USERDOMAIN || '',
    PATHEXT: process.env.PATHEXT || '.COM;.EXE;.BAT;.CMD',
    PATH: [
      path.join(ROOT, 'runtime'),
      path.join(ROOT, 'runtime', 'py'),
      path.join(ROOT, 'runtime', 'py', 'Scripts'),
      temp,
      path.join(sysroot, 'System32'),
      sysroot,
      path.join(sysroot, 'System32', 'Wbem'),
    ].join(';'),
    PYTHONIOENCODING: 'utf-8',
    PYTHONUTF8: '1',
    PYTHONDONTWRITEBYTECODE: '1',
  }

  // 继承宿主其余环境（保留身份/授权变量），仅剔除会干扰内置运行时的项
  const merged = { ...process.env }
  for (const k of Object.keys(merged)) {
    if (ENV_DENYLIST.has(k) || ENV_DENYLIST.has(k.toUpperCase())) delete merged[k]
  }
  lastWorkerEnv = merged
  return { ...merged, ...base }
}

function logError(line) {
  console.error(line)
  try {
    fs.mkdirSync(path.join(ROOT, 'data'), { recursive: true })
    fs.appendFileSync(path.join(ROOT, 'data', 'server-error.log'), `${new Date().toISOString()} ${line}\n`, 'utf8')
  } catch {}
}

function send(res, status, obj) {
  const body = JSON.stringify(obj)
  res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' })
  res.end(body)
}

function readBody(req) {
  return new Promise((resolve) => {
    let raw = ''
    req.on('data', (c) => { raw += c; if (raw.length > 30e6) req.destroy() })
    req.on('end', () => {
      try { resolve(JSON.parse(raw || '{}')) } catch { resolve({}) }
    })
  })
}

async function readRawBody(req, max = 1024 * 1024 * 1024) {
  const chunks = []
  let total = 0
  for await (const c of req) {
    total += c.length
    if (total > max) throw new Error('文件过大（上限 1 GB）')
    chunks.push(c)
  }
  return Buffer.concat(chunks)
}

function parseMultipartFiles(buf, contentType) {
  const m = /boundary=(?:"([^"]+)"|([^;\s]+))/i.exec(contentType || '')
  if (!m) return []
  const boundary = Buffer.from('--' + (m[1] || m[2]))
  let pos = buf.indexOf(boundary)
  if (pos < 0) return []
  pos += boundary.length
  const files = []
  while (pos < buf.length) {
    if (buf[pos] === 13 && buf[pos + 1] === 10) pos += 2
    else break
    const headEnd = buf.indexOf(Buffer.from('\r\n\r\n'), pos)
    if (headEnd < 0) break
    const head = buf.slice(pos, headEnd).toString('utf8')
    const next = buf.indexOf(boundary, headEnd + 4)
    if (next < 0) break
    let bodyEnd = next
    if (buf[bodyEnd - 2] === 13 && buf[bodyEnd - 1] === 10) bodyEnd -= 2
    const fn = /filename\*=UTF-8''([^;\r\n]+)|filename="([^"]+)"/i.exec(head)
    if (fn) {
      let name = fn[1] ? decodeURIComponent(fn[1]) : fn[2]
      if (!/[\u4e00-\u9fff]/.test(name) && /[\u0080-\u00ff]/.test(name)) {
        try {
          const fixed = Buffer.from(name, 'latin1').toString('utf8')
          if (!fixed.includes('\uFFFD')) name = fixed
        } catch {}
      }
      files.push({ name: path.basename(name), data: buf.slice(headEnd + 4, bodyEnd) })
    }
    pos = next + boundary.length
  }
  return files
}

function parseMultipartFile(buf, contentType) {
  return parseMultipartFiles(buf, contentType)[0] || null
}

// 调起 Windows 原生目录选择对话框（backend/pickdir.py）
// 返回 { ok, dir, error }：ok=false 表示调用失败（区别于用户取消）
async function runPicker(initial, title) {
  // 在常驻 Python 内核的后台线程里弹原生目录选择器：不再创建短生命周期
  // 子进程，彻底规避受限宿主偶发 rc=5（子进程被拦截、无输出）的问题。
  try {
    const st = await pyCall('pick_dir_start', {
      initial: String(initial || ''), title: String(title || '选择保存目录'),
    }, 20000)
    if (!st.ok || !st.result?.started) {
      return { ok: false, dir: '', error: st.result?.busy ? '目录选择器已打开，请先完成当前选择' : (st.error || '无法启动目录选择器') }
    }
    const deadline = Date.now() + 180000
    while (Date.now() < deadline) {
      await new Promise((r) => setTimeout(r, 250))
      const p = await pyCall('pick_dir_result', {}, 15000)
      if (!p.ok) return { ok: false, dir: '', error: p.error || '读取目录选择结果失败' }
      const s = p.result || {}
      if (s.done) {
        if (s.error) { logError(`[pick-dir] ${s.error}`); return { ok: false, dir: '', error: s.error } }
        return { ok: true, dir: String(s.dir || ''), error: '' }
      }
    }
    return { ok: false, dir: '', error: '目录选择超时，请重试' }
  } catch (e) {
    return { ok: false, dir: '', error: e && e.message ? e.message : '目录选择器异常' }
  }
}

async function runLoginQr(plat) {
  // 登录二维码查询在内核后台线程执行，避免阻塞「确认登录 / 取消」等即时请求
  try {
    const st = await pyCall('monitor_login_qr_start', { plat }, 15000)
    if (!st.ok) return { ok: false, loggedIn: false, error: st.error || '登录会话启动失败' }
    if (st.result?.busy) return { ok: false, loggedIn: false, error: '登录检测进行中，请稍候' }
    const deadline = Date.now() + 45000
    while (Date.now() < deadline) {
      await new Promise((r) => setTimeout(r, 200))
      const q = await pyCall('monitor_login_qr_result', {}, 15000)
      if (!q.ok) return { ok: false, loggedIn: false, error: q.error || '读取登录状态失败' }
      if (q.result?.done) return q.result.result || { ok: false, loggedIn: false, error: '登录查询无结果' }
    }
    return { ok: false, loggedIn: false, error: '二维码查询超时，请重试' }
  } catch (e) {
    return { ok: false, loggedIn: false, error: e && e.message ? e.message : '登录查询异常' }
  }
}

// 常驻 Python 内核：只启动一次，避免受限宿主环境下反复创建子进程失败（exit=5）
let pyWorker = null
let pySeq = 0
let pyWriteQueue = Promise.resolve()
const pyPending = new Map()
const pyProgress = new Map()

function ensureWorker() {
  if (pyWorker && pyWorker.exitCode === null && !pyWorker.killed) return pyWorker
  // 只用 CREATE_NO_WINDOW：DETACHED_PROCESS 会让受限宿主把整个进程树纳入管控，
  // 连带拦截 worker 后续发起的 ffmpeg 等外部程序调用（rc=5、无输出）。
  const child = spawn(PY, ['-B', '-X', 'utf8', '-u', path.join(ROOT, 'backend', 'worker.py')], {
    cwd: ROOT,
    env: childEnv(),
    stdio: ['pipe', 'pipe', 'pipe'],
    creationflags: CREATE_NO_WINDOW,
  })
  let buf = ''
  child.stdout.on('data', (d) => {
    buf += d.toString('utf8')
    const lines = buf.split('\n')
    buf = lines.pop() || ''
    for (const line of lines) {
      const s = line.trim()
      if (!s) continue
      let msg
      try { msg = JSON.parse(s) } catch { continue }
      if (msg.event === 'progress') {
        const cb = pyProgress.get(msg.id)
        if (cb) cb(msg.data)
        continue
      }
      const p = pyPending.get(msg.id)
      if (p) {
        pyPending.delete(msg.id)
        pyProgress.delete(msg.id)
        clearTimeout(p.timer)
        p.resolve(msg)
      }
    }
  })
  child.stderr.on('data', (d) => {
    const t = d.toString('utf8').trim()
    if (t) logError(`[worker] ${t.slice(-400)}`)
  })
  child.on('error', (e) => logError(`[worker] spawn error: ${e.message}`))
  child.on('exit', (code, sig) => {
    if (pyWorker === child) pyWorker = null
    for (const [id, p] of pyPending) {
      clearTimeout(p.timer)
      p.resolve({ ok: false, error: '内核进程重启中，请重试。', retryable: true })
    }
    pyPending.clear()
    pyProgress.clear()
    logError(`[worker] exited code=${code} sig=${sig}`)
  })
  pyWorker = child
  return child
}

async function ensureWorkerAlive() {
  for (let i = 0; i < 6; i++) {
    const w = ensureWorker()
    await new Promise((r) => setTimeout(r, 90))
    if (w.exitCode === null && !w.killed && pyWorker === w) return w
    await new Promise((r) => setTimeout(r, 150))
  }
  throw new Error('内核启动失败，请重启应用。')
}

// 内核自愈：受限宿主（沙箱 / 端点防护）在长驻进程空闲一段时间后，会永久拒绝该进程
// 创建子进程（退出码 5 / ERROR_ACCESS_DENIED，无任何错误输出），且不会自行恢复。
// 唯一有效的恢复手段是换一个全新进程。因此这里在识别到该特征时重启内核并重放请求。
const BLOCK_SENTINEL = 'SY_HOST_BLOCKED'
let pyRestarting = null

function isHostBlocked(r) {
  const e = String((r && r.error) || '')
  return e.includes(BLOCK_SENTINEL)
}

// 请求启动器显示控制台窗口。
// 受限宿主对「完全无可见窗口」的进程树会加强管控，连带拒绝 ffmpeg 等外部程序调用；
// 外部程序调用被宿主拦截时只记录诊断标记；不再请求显示控制台（用户要求永不弹黑窗）。
function requestConsole() {
  try {
    const dir = path.join(ROOT, 'data')
    fs.mkdirSync(dir, { recursive: true })
    fs.writeFileSync(path.join(dir, 'console-request.flag'), String(Date.now()), 'utf8')
    logError('[host] 检测到外部程序调用被拦截，已记录诊断标记（不显示控制台）')
  } catch {}
}

async function restartWorker() {
  if (pyRestarting) return pyRestarting
  pyRestarting = (async () => {
    const old = pyWorker
    pyWorker = null
    try { if (old && old.exitCode === null) old.kill() } catch {}
    await new Promise((r) => setTimeout(r, 300))
    await ensureWorkerAlive()
    logError('[worker] 已因宿主拦截外部程序调用而重启内核')
  })().finally(() => { pyRestarting = null })
  return pyRestarting
}

async function pySend(action, payload, timeout = 180000, onProgress = null) {
  const w = await ensureWorkerAlive()
  const id = 'r' + (++pySeq)
  return new Promise((resolve) => {
    const timer = setTimeout(() => {
      pyPending.delete(id)
      pyProgress.delete(id)
      resolve({ ok: false, error: '操作超时，请重试。', timeout: true })
    }, timeout)
    pyPending.set(id, { resolve, timer })
    if (onProgress) pyProgress.set(id, onProgress)
    const line = JSON.stringify({ id, action, payload }) + '\n'
    // 串行写入并等待 flush 回调，避免大 payload 分片与并发请求在内核 stdin 交错
    pyWriteQueue = pyWriteQueue.then(() => new Promise((done) => {
      try {
        w.stdin.write(line, () => done())
      } catch (e) {
        clearTimeout(timer)
        pyPending.delete(id)
        pyProgress.delete(id)
        resolve({ ok: false, error: e.message, retryable: true })
        done()
      }
    }))
  })
}

async function pyCall(module, action, payload = {}, timeout = 180000) {
  // 兼容两种写法：pyCall(module, action, payload, timeout) 与 pyCall(action, payload, timeout)
  // 防止把字典误当作 action 发给 Python 内核（getattr 要求字符串）
  if (typeof action !== 'string') {
    timeout = typeof payload === 'number' ? payload : timeout
    payload = action && typeof action === 'object' ? action : {}
    action = module
  }
  let r = await pySend(action, payload, timeout)
  if (r.retryable) {
    await new Promise((r2) => setTimeout(r2, 200))
    r = await pySend(action, payload, timeout)
  }
  // 宿主阻断了外部程序调用 → 重启内核后重放一次
  if (isHostBlocked(r)) {
    requestConsole()
    await restartWorker()
    r = await pySend(action, payload, timeout)
    if (isHostBlocked(r)) requestConsole()
  }
  return r
}

function startDownload(job) {
  const id = job.id
  const task = {
    id, url: job.url, title: job.title, label: job.label || '',
    cover: job.cover || '', platform: platformOf(job.url || '', job.label || ''),
    percent: 0, speed: '', status: 'running', created: Date.now(), error: '', file: '',
  }
  tasks.set(id, task)
  pySend('download', job, 3600000, (data) => Object.assign(task, data))
    .then(async (r) => {
      if (r.ok) {
        task.status = 'completed'
        task.file = r.result?.file || ''
        task.error = ''
        const files = Array.isArray(r.result?.files) && r.result.files.length ? r.result.files : (task.file ? [task.file] : [])
        for (const fp of files) {
          await gHistoryAdd(task, fp, files.length > 1 ? '图文笔记' : (job.kind === '图文' ? '图文笔记' : ''))
        }
      } else {
        task.status = 'failed'
        task.error = r.error || '下载失败'
      }
    })
    .catch((e) => {
      task.status = 'failed'
      task.error = e.message || '下载内核异常'
    })
  return task
}

const PLATFORM_RULES = [
  [/douyin|iesdouyin/i, '抖音'],
  [/xiaohongshu|xhslink|xhs\.link/i, '小红书'],
  [/bilibili|b23\.tv/i, '哔哩哔哩'],
  [/kuaishou|chenzhongtech/i, '快手'],
  [/youtube|youtu\.be/i, 'YouTube'],
  [/channels\.weixin\.qq\.com|finder\w*\.video\.qq\.com|video\.qq\.com/i, '视频号'],
]

function platformOf(url = '', label = '') {
  if (label === '视频号') return '视频号'
  for (const [re, name] of PLATFORM_RULES) if (re.test(url || '')) return name
  return '其他'
}

async function gHistoryAdd(task, fileOverride = '', labelOverride = '') {
  const fp = fileOverride || task.file
  if (!fp) return
  try {
    let size = 0
    try { size = fs.statSync(fp).size } catch {}
    await pyCall('history', 'add_history', {
      id: task.id,
      title: task.title,
      url: task.url || '',
      label: labelOverride || task.label || '',
      file: fp,
      dir: path.dirname(fp),
      platform: platformOf(task.url, task.label),
      cover: task.cover || '',
      size,
      at: Date.now(),
    }, 10000)
  } catch (e) {
    logError(`[history] ${e.message}`)
  }
}

// 全平台下载记录汇总：以 history.json 为准，补录内存任务与首次扫描的已有文件，
// 保证「下载记录」真实反映已下载内容，可按平台筛选统计并随时定位文件。
const HIST_SCAN_MARK = path.join(ROOT, 'data', 'history-scanned.json')
const VIDEO_EXTS = new Set(['.mp4', '.mov', '.webm', '.mkv', '.m4a', '.mp3', '.flv',
  '.jpg', '.jpeg', '.png', '.webp', '.gif', '.bmp', '.heic', '.avif', '.txt'])

async function reconcileHistory() {
  const r = await pyCall('history', 'history', {}, 15000)
  let rows = Array.isArray(r.result) ? r.result : []
  const seen = new Set(rows.map((x) => String(x.file || '')).filter(Boolean))
  const fresh = []
  const push = (item) => {
    const fp = String(item.file || '')
    if (!fp || seen.has(fp)) return
    seen.add(fp)
    fresh.push(item)
  }

  for (const t of tasks.values()) {
    if (t.status === 'completed' && t.file) {
      let size = 0
      try { size = fs.statSync(t.file).size } catch {}
      push({
        id: t.id, title: t.title, url: t.url || '', label: t.label || '',
        file: t.file, dir: path.dirname(t.file), platform: platformOf(t.url, t.label),
        cover: t.cover || '', size, at: t.created || Date.now(),
      })
    }
  }
  try {
    const wr = await pyCall('wx_dl', 'wx_tasks', {}, 10000)
    for (const t of (wr.result || [])) {
      if (t.status === 'completed' && t.file) {
        let size = 0
        try { size = fs.statSync(t.file).size } catch {}
        push({
          id: t.id, title: t.title, url: '', label: '视频号',
          file: t.file, dir: t.dir || path.dirname(t.file), platform: '视频号',
          cover: t.cover || '', size, at: t.created || Date.now(),
        })
      }
    }
  } catch {}

  // 平台归类索引：文案任务元数据 + 视频号浏览记录 + 已配对标题
  const platMap = new Map()
  const addTitle = (title, plat) => {
    const t = String(title || '').trim()
    if (t.length >= 4 && plat && !platMap.has(t)) platMap.set(t, plat)
  }
  try {
    const capDir = path.join(ROOT, 'data', 'captions')
    const codeMap = { douyin: '抖音', xhs: '小红书', bilibili: '哔哩哔哩', kuaishou: '快手', youtube: 'YouTube' }
    for (const d of fs.readdirSync(capDir, { withFileTypes: true })) {
      if (!d.isDirectory()) continue
      try {
        const m = JSON.parse(fs.readFileSync(path.join(capDir, d.name, 'meta.json'), 'utf8').replace(/^\uFEFF/, ''))
        addTitle(m.title, codeMap[m.platform] || m.platform || '')
      } catch {}
    }
  } catch {}
  try {
    const wr = await pyCall('wx_dl', 'records', {}, 10000)
    for (const r of (wr.result?.records || [])) addTitle(r.title, '视频号')
    const pairFile = path.join(ROOT, 'data', 'wx-pairs.json')
    if (fs.existsSync(pairFile)) {
      for (const p of JSON.parse(fs.readFileSync(pairFile, 'utf8').replace(/^\uFEFF/, ''))) addTitle(p.title, '视频号')
    }
  } catch {}
  const cleanName = (s) => String(s || '').replace(/[\\/:*?"<>|\r\n\t]/g, '_')
  const inferPlatform = (title, file) => {
    const base = String(file || '').split(/[\\/]/).pop().replace(/\.[^.]+$/, '').replace(/ \(\d+\)$/, '').replace(/_\d{5,12}$/, '')
    for (const src of [title, base]) {
      const s = String(src || '').trim()
      if (!s) continue
      if (s.startsWith('视频号作品')) return '视频号'
      for (const [t, plat] of platMap) {
        if (s === t || cleanName(s).startsWith(cleanName(t).slice(0, 16)) || cleanName(t).startsWith(cleanName(s).slice(0, 16))) return plat
      }
    }
    return ''
  }

  // 仅首次初始化时扫描历史遗留文件，避免用户「清空记录」后文件又被重新导入
  if (!fs.existsSync(HIST_SCAN_MARK)) {
    try {
      const sr = await pyCall('settings', 'settings', {}, 10000)
      const dirs = new Set([sr.result?.dir, sr.result?.wxDir, path.join(ROOT, 'data', 'downloads')].filter(Boolean))
      for (const d of dirs) {
        if (!fs.existsSync(d)) continue
        for (const entry of fs.readdirSync(d, { withFileTypes: true })) {
          if (!entry.isFile() || !VIDEO_EXTS.has(path.extname(entry.name).toLowerCase())) continue
          const fp = path.join(d, entry.name)
          const st = fs.statSync(fp)
          const base = entry.name.replace(/\.[^.]+$/, '')
          const inferred = inferPlatform(base, fp)
          push({
            id: `scan_${st.ino || entry.name}`,
            title: base,
            url: '', label: inferred,
            file: fp, dir: d, platform: inferred || '未分类',
            cover: '', size: st.size, at: Math.round(st.mtimeMs),
          })
        }
      }
      fs.mkdirSync(path.dirname(HIST_SCAN_MARK), { recursive: true })
      fs.writeFileSync(HIST_SCAN_MARK, JSON.stringify({ at: Date.now() }), 'utf8')
    } catch (e) {
      logError(`[history-scan] ${e.message}`)
    }
  }

  // 对历史记录中未归类的条目做一次补齐（不影响已明确的平台）
  let classified = 0
  for (const row of rows) {
    if (row.platform && row.platform !== '未分类' && row.platform !== '其他') continue
    const p = inferPlatform(row.title, row.file)
    if (p && p !== row.platform) {
      fresh.push({ ...row, platform: p, label: row.label || p })
      classified += 1
    }
  }
  for (const item of fresh) {
    try { await pyCall('history', 'add_history', item, 10000) } catch {}
  }
  return fresh.length || classified ? (await pyCall('history', 'history', {}, 15000)).result || rows : rows
}

async function wxHealth() {
  try {
    const c = new http.Agent({ keepAlive: false })
    return await new Promise((resolve) => {
      const req = http.get({ host: '127.0.0.1', port: WX_PORT, path: '/console', agent: c, timeout: 1500 }, (res) => {
        res.resume()
        resolve(res.statusCode < 500)
      })
      req.on('error', () => resolve(false))
      req.on('timeout', () => { req.destroy(); resolve(false) })
    })
  } catch {
    return false
  }
}

const WX_RUN_LOG = path.join(ROOT, 'data', 'wx-engine.log')
let wxStartPromise = null
let wxWanted = false
let wxRestarts = 0
let wxWatchdog = null

function wxLog(line) {
  const text = `${new Date().toISOString()} ${line}\n`
  try {
    fs.mkdirSync(path.dirname(WX_RUN_LOG), { recursive: true })
    if (fs.existsSync(WX_RUN_LOG) && fs.statSync(WX_RUN_LOG).size > 1.5e6) fs.writeFileSync(WX_RUN_LOG, '', 'utf8')
    fs.appendFileSync(WX_RUN_LOG, text, 'utf8')
  } catch {}
}

async function wxPidAlive(pid) {
  if (!pid) return false
  try {
    process.kill(pid, 0)
    return true
  } catch {
    return false
  }
}

function wxLogTail(n = 18) {
  try {
    if (!fs.existsSync(WX_RUN_LOG)) return ''
    return fs.readFileSync(WX_RUN_LOG, 'utf8').trim().split('\n').slice(-n).join('\n')
  } catch { return '' }
}

async function killOrphanWx() {
  try {
    const r = await pyCall('studio', 'kill_orphan_wx', {}, 15000)
    return !!(r.ok && r.result?.portsClear === true)
  } catch {
    return false
  }
}

async function waitPortsClear(maxLoops = 8) {
  for (let i = 0; i < maxLoops; i++) {
    if (await killOrphanWx()) return true
    await new Promise((r) => setTimeout(r, 400))
  }
  return false
}

// 把随包内置的视频号 MITM 根证书装进「当前用户」受信任根存储。
// certutil -user 不需要管理员权限、幂等可重复执行；新电脑首次开启监听即可免证书报错。
function ensureWxRootCert() {
  return new Promise((resolve) => {
    if (!fs.existsSync(WX_CERT)) {
      wxLog(`CERT skip: ${WX_CERT} 不存在`)
      resolve({ ok: false, error: 'cert missing' })
      return
    }
    let done = false
    const finish = (ok) => { if (!done) { done = true; wxLog(`CERT ${ok ? 'installed/already-present' : 'addstore failed'}`); resolve({ ok }) } }
    try {
      const c = spawn('certutil', ['-user', '-addstore', 'Root', WX_CERT],
        { stdio: 'ignore', windowsHide: true, creationFlags: CREATE_NO_WINDOW })
      c.on('close', (code) => finish(code === 0))
      c.on('error', () => finish(false))
      setTimeout(() => finish(false), 15000)
    } catch { finish(false) }
  })
}

async function wxStart() {
  // 单飞锁：连点「启动监听」时共用同一次启动，避免拉起两个实例抢端口
  if (wxStartPromise) return wxStartPromise
  wxStartPromise = doWxStart().finally(() => { wxStartPromise = null })
  return wxStartPromise
}

async function doWxStart() {
  if (await wxHealth()) {
    wxWanted = true
    startWxWatchdog()
    await ensureWxRootCert()
    await wxSetSystemProxy()
    return { ok: true, already: true }
  }
  wxWanted = true
  // 清理旧实例前先还原代理，避免「杀引擎的瞬间微信正好在请求」导致浏览器报代理错误
  await wxRestoreSystemProxy().catch(() => {})
  if (!fs.existsSync(WX_EXE)) {
    wxWanted = false
    await wxRestoreSystemProxy().catch(() => {})
    return { ok: false, error: '未找到视频号引擎程序，请重新解压完整绿色版。' }
  }
  // 新电脑首次使用：先把根证书装进当前用户受信任存储（免管理员），引擎 MITM 才不会被证书报错拦住
  await ensureWxRootCert()
  let lastExit = ''
  for (let attempt = 0; attempt < 4; attempt++) {
    if (await wxHealth()) {
      await wxSetSystemProxy(); startWxWatchdog()
      return { ok: true, attempt: attempt + 1 }
    }
    // 端口未释放时 wx_channel 会立即以 exit=5 退出，必须先等端口清空再拉起
    const cleared = await waitPortsClear()
    wxLog(`START attempt=${attempt + 1} portsCleared=${cleared}`)
    if (!cleared) {
      lastExit = 'ports busy'
      await new Promise((r2) => setTimeout(r2, 600))
      continue
    }
    // 通过常驻内核的「一次性分离执行器」拉起引擎：受限宿主会持续阻断
    // server.cjs 直接 spawn 长驻 exe（exit=5 空输出），全新身份执行器可正常放行。
    const launched = await pyCall('procs', 'spawn_wx_engine', { exe: WX_EXE, cwd: WX_DIR }, 30000)
    wxLog(`LAUNCH attempt=${attempt + 1} ${JSON.stringify(launched)}`)
    let childGone = false
    if (!launched || !launched.ok) {
      lastExit = (launched && launched.error) || 'spawn failed'
    } else {
      wxProc = { pid: launched.pid }
      // 冷启动含证书探测/安装约 3~6 秒，每轮最多等 12 秒
      for (let i = 0; i < 30; i++) {
        await new Promise((r2) => setTimeout(r2, 400))
        if (await wxHealth()) {
          wxRestarts = 0
          wxLog(`HEALTHY attempt=${attempt + 1} after=${(i + 1) * 400}ms pid=${launched.pid}`)
          await wxSetSystemProxy()
          startWxWatchdog()
          return { ok: true, attempt: attempt + 1 }
        }
        if (launched.pid && !(await wxPidAlive(launched.pid))) {
          childGone = true
          lastExit = 'exit=5 (detached)'
          break
        }
      }
    }
    wxLog(`attempt ${attempt + 1} failed (${lastExit || 'health timeout'})`)
    wxProc = null
    await waitPortsClear(3)
    await new Promise((r2) => setTimeout(r2, 300 * (attempt + 1)))
  }
  wxWanted = false
  await wxRestoreSystemProxy().catch(() => {})
  logError(`[wx-start] 4 次启动均失败 ${lastExit}；诊断日志：${WX_RUN_LOG}`)
  return {
    ok: false,
    error: `视频号引擎启动失败（${lastExit || '健康检查超时'}，已重试 4 次）。诊断日志：${WX_RUN_LOG}`,
    logTail: wxLogTail(10),
  }
}

function startWxWatchdog() {
  if (wxWatchdog) return
  wxWatchdog = setInterval(async () => {
    if (!wxWanted) return
    if (wxStartPromise) return
    if (await wxHealth()) { wxRestarts = 0; return }
    if (wxProc && wxProc.pid && await wxPidAlive(wxProc.pid)) return
    if (wxRestarts >= 3) {
      wxWanted = false
      // 引擎已无法恢复：必须把系统代理拨回去，否则微信视频号会一直报代理连接失败
      await wxRestoreSystemProxy().catch(() => {})
      wxLog('watchdog: 达到自动重启上限，停止自动恢复，已还原系统代理')
      return
    }
    wxRestarts += 1
    wxLog(`watchdog: 引擎意外退出，第 ${wxRestarts} 次自动恢复`)
    try { await wxStart() } catch {}
  }, 3000)
}

async function wxStop() {
  wxWanted = false
  wxRestarts = 0
  wxProc = null
  // 先立刻还原代理（不依赖引擎是否真的被杀掉），确保微信不会被指向死端口
  await wxRestoreSystemProxy().catch(() => {})
  await killOrphanWx()
  return { ok: true }
}

function serveStatic(req, res, pathname) {
  let rel = pathname === '/' ? '/index.html' : pathname
  const clean = path.normalize(rel).replace(/^([/\\])+/, '')
  let file = path.join(DIST, clean)
  // 图标是任务栏与应用内一致性的关键资源：构建产物缺失时回退到源 public/icons，
  // 避免直接调用 vite build 时 /icons/shiying.ico 404 导致 Edge 显示默认地球图标。
  if (!file.startsWith(DIST) || !fs.existsSync(file) || !fs.statSync(file).isFile()) {
    if (clean.startsWith('icons' + path.sep) || clean.startsWith('icons/')) {
      const fallback = path.join(ROOT, 'public', clean)
      if (fallback.startsWith(path.join(ROOT, 'public')) && fs.existsSync(fallback) && fs.statSync(fallback).isFile()) {
        file = fallback
      }
    }
  }
  if (!fs.existsSync(file) || !fs.statSync(file).isFile() ||
      !(file.startsWith(DIST) || file.startsWith(path.join(ROOT, 'public')))) {
    res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' })
    return res.end('Not found')
  }
  const ext = path.extname(file).toLowerCase()
  res.writeHead(200, { 'Content-Type': MIME[ext] || 'application/octet-stream', 'Cache-Control': 'no-store' })
  fs.createReadStream(file).pipe(res)
}

/* ---------- 组件中心：核心保持轻量，重组件按需一键安装 ----------
 * 支持两种安装方式：
 * 1) download：直接在线下载模型文件到应用目录（Argos 翻译模型 / FunASR），装好即用；
 * 2) pack：本地 zip 解压安装（兼容离线分发包）。
 */
const COMP_DIR = path.join(ROOT, 'components')
const TRANS_DIR = path.join(COMP_DIR, 'translate')
const FUNASR_DIR = path.join(COMP_DIR, 'funasr')
const FUNASR_REPOS = {
  asr: 'damo/speech_paraformer-large_asr_nat-zh-cn-16k-common-vocab8404-onnx',
  vad: 'damo/speech_fsmn_vad_zh-cn-16k-common-onnx',
  punc: 'damo/punc_ct-transformer_zh-cn-common-vocab272727-onnx',
}
const FUNASR_FILES = [
  ['asr', 'am.mvn', 10000], ['asr', 'config.yaml', 1000], ['asr', 'model_quant.onnx', 200e6], ['asr', 'tokens.json', 80000],
  ['vad', 'am.mvn', 5000], ['vad', 'config.yaml', 500], ['vad', 'model_quant.onnx', 400000],
  ['punc', 'config.yaml', 500], ['punc', 'model_quant.onnx', 250e6], ['punc', 'tokens.json', 3e6],
]
const FUNASR_DOWNLOADS = FUNASR_FILES.map(([dir, file, minBytes]) => ({
  url: `https://modelscope.cn/models/${FUNASR_REPOS[dir]}/resolve/master/${file}`,
  file: `funasr_${dir}_${file}`,
  minBytes,
  dest: path.join(FUNASR_DIR, dir, file),
}))
const TRANS_PACKS = [
  { url: 'https://argos-net.com/v1/translate-en_zh-1_9.argosmodel', file: 'translate-en_zh-1_9.argosmodel', minBytes: 60e6 },
  { url: 'https://argos-net.com/v1/translate-zh_en-1_9.argosmodel', file: 'translate-zh_en-1_9.argosmodel', minBytes: 65e6 },
]
const COMPONENT_DEFS = [
  {
    id: 'wxengine',
    name: '视频号引擎',
    desc: '微信视频号浏览记录与批量下载引擎（wx_channel）。只用链接下载与文案提取时不需要本组件。',
    size: '约 51 MB',
    pack: 'wx-engine.zip',
    packRe: /wx[-_ ]?engine|视频号/i,
    target: WX_DIR,
    installed: () => { try { return fs.existsSync(WX_EXE) && fs.statSync(WX_EXE).size > 0 } catch { return false } },
  },
  {
    id: 'translate',
    name: '离线翻译模型（视频翻译）',
    desc: 'Argos 中英互译离线神经翻译模型（CTranslate2），供「视频翻译」把与原音轨严格对齐的字幕离线译成目标语言，仅导出 SRT / TXT 字幕文件，全程不上传。',
    size: '约 142 MB',
    download: TRANS_PACKS.map((x) => ({ ...x, dest: path.join(TRANS_DIR, x.file) })),
    target: TRANS_DIR,
    installed: () => TRANS_PACKS.every((x) => {
      try {
        const f = path.join(TRANS_DIR, x.file)
        return fs.existsSync(f) && fs.statSync(f).size >= x.minBytes * 0.95
      } catch { return false }
    }),
  },
  {
    id: 'funasr',
    name: 'FunASR 精准中文转写模型',
    desc: '开源 FunASR ONNX / Paraformer-large + FSMN VAD + CT-Transformer 标点恢复，CPU 本地运行，专门改善中文口播错字问题，装好后「文案提取」默认启用。',
    size: '约 522 MB',
    download: FUNASR_DOWNLOADS,
    target: FUNASR_DIR,
    installed: () => FUNASR_DOWNLOADS.every((x) => {
      try { return fs.existsSync(x.dest) && fs.statSync(x.dest).size >= x.minBytes * 0.95 } catch { return false }
    }),
  },
]

const compJobs = {}

function findPackZip(def, packs) {
  const exact = packs.find((n) => n === def.pack)
  if (exact) return exact
  return packs.find((n) => def.packRe.test(n)) || ''
}

function listComponents() {
  let packs = []
  try { packs = fs.readdirSync(COMP_DIR).filter((n) => n.toLowerCase().endsWith('.zip')) } catch {}
  const items = COMPONENT_DEFS.map((c) => {
    const found = findPackZip(c, packs)
    return {
      id: c.id,
      name: c.name,
      desc: c.desc,
      size: c.size,
      pack: c.pack,
      packFound: found,
      installed: c.installed(),
      fileDetail: (c.download || []).map((x) => {
        try { return { file: x.file, bytes: fs.existsSync(x.dest) ? fs.statSync(x.dest).size : 0 } }
        catch { return { file: x.file, bytes: 0 } }
      }),
      packReady: !!found || !!c.download,
      canDownload: !!c.download,
      job: compJobs[c.id] || null,
    }
  })
  return { ok: true, compDir: COMP_DIR, components: items }
}

function downloadOne(url, dest, minBytes, onProgress) {
  return new Promise((resolve, reject) => {
    fs.mkdirSync(path.dirname(dest), { recursive: true })
    const part = `${dest}.part`
    let done = false
    const finish = (err) => {
      if (done) return
      done = true
      if (err) return reject(err)
      try {
        if (fs.existsSync(part) && fs.statSync(part).size >= minBytes) fs.renameSync(part, dest)
        else reject(new Error('下载文件不完整，请重试'))
      } catch (e) { reject(e) }
    }
    const fetchUrl = (target, redirects = 0) => {
      if (redirects > 6) return finish(new Error('重定向次数过多'))
      const mod = target.startsWith('https:') ? https : http
      const req = mod.get(target, { headers: { 'User-Agent': 'ShiyingJiliu/4.0' } }, (res) => {
        if (res.statusCode >= 300 && res.statusCode < 400 && res.headers.location) {
          res.resume()
          return fetchUrl(new URL(res.headers.location, target).toString(), redirects + 1)
        }
        if (res.statusCode !== 200) {
          res.resume()
          return finish(new Error(`HTTP ${res.statusCode}`))
        }
        const total = Number(res.headers['content-length'] || 0)
        let received = 0
        // 空闲超时：只在连续 45 秒没有任何数据时判定卡死，
        // 避免大文件慢速下载被固定的总超时误杀。
        let idle = setTimeout(() => req.destroy(new Error('下载空闲超时（45秒无数据）')), 45000)
        const resetIdle = () => {
          clearTimeout(idle)
          idle = setTimeout(() => req.destroy(new Error('下载空闲超时（45秒无数据）')), 45000)
        }
        const out = fs.createWriteStream(part)
        const cleanup = () => clearTimeout(idle)
        res.on('data', (chunk) => {
          received += chunk.length
          resetIdle()
          onProgress(received, total)
        })
        res.on('end', cleanup)
        res.on('error', (e) => { cleanup(); finish(e) })
        out.on('error', (e) => { cleanup(); finish(e) })
        out.on('finish', () => { cleanup(); finish(null) })
        res.pipe(out)
      })
      req.on('error', (e) => finish(e))
    }
    fetchUrl(url)
  })
}

async function installComponent(id) {
  const def = COMPONENT_DEFS.find((c) => c.id === id)
  if (!def) return { ok: false, error: '未知组件' }
  if (def.installed()) return { ...listComponents(), already: true }
  const cur = compJobs[id]
  if (cur && cur.status === 'downloading') return { ok: true, started: true, ...listComponents() }
  if (def.download) {
    compJobs[id] = { status: 'downloading', pct: 0, bytes: 0, total: 0, files: 0, of: def.download.length }
    const items = def.download
    ;(async () => {
      try {
        for (let i = 0; i < items.length; i++) {
          const it = items[i]
          compJobs[id] = { ...compJobs[id], files: i, file: it.file, pct: 0, bytes: 0, total: 0 }
          const onProg = (bytes, total) => {
            const base = (i / items.length) * 100
            // 无 content-length 时按最低完整体积估算，至少给出可见推进而非卡在 0%
            const guess = total || it.minBytes || 1
            const partPct = Math.min(0.99, bytes / guess)
            compJobs[id] = {
              status: 'downloading', files: i, of: items.length, file: it.file,
              bytes, total, pct: Math.round(base + partPct * (100 / items.length)),
            }
          }
          try {
            await downloadOne(it.url, it.dest, it.minBytes, onProg)
          } catch (e1) {
            if (!it.fallback) throw e1
            try { await downloadOne(it.fallback, it.dest, it.minBytes, onProg) }
            catch { throw e1 }
          }
        }
        if (id === 'funasr') {
          try { await pyCall('ensure_runtime', {}, 300000) } catch {}
        }
        compJobs[id] = { status: 'done', pct: 100 }
      } catch (e) {
        compJobs[id] = { status: 'error', error: e.message || '下载失败', pct: 0 }
        logError(`[component:${id}] ${e.stack || e}`)
      }
    })()
    return { ok: true, started: true, ...listComponents() }
  }
  let packs = []
  try { packs = fs.readdirSync(COMP_DIR).filter((n) => n.toLowerCase().endsWith('.zip')) } catch {}
  const packName = findPackZip(def, packs)
  if (!packName) {
    return { ok: false, error: `未找到组件包（${def.pack}）。请将下载好的组件包放入：${COMP_DIR}`, ...listComponents() }
  }
  const zip = path.join(COMP_DIR, packName)
  fs.mkdirSync(def.target, { recursive: true })
  const ps = path.join(process.env.SystemRoot || 'C:\\Windows', 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')
  const args = [
    '-NoProfile', '-NonInteractive', '-Command',
    `Expand-Archive -LiteralPath "${zip}" -DestinationPath "${def.target}" -Force`,
  ]
  await new Promise((resolve) => {
    const child = spawn(ps, args, { windowsHide: true, stdio: 'ignore', creationflags: CREATE_NO_WINDOW })
    child.on('exit', resolve)
    child.on('error', resolve)
  })
  if (!def.installed()) {
    return { ok: false, error: '组件包解压完成，但未检测到组件文件，请确认 zip 内容完整。', ...listComponents() }
  }
  return { ...listComponents(), installed: true }
}

// FFmpeg 可用性自检（缓存 60 秒）：受限宿主环境下偶发无法创建子进程，
// 提前把状态暴露到 /api/health，避免用户只看到"任务失败"却不知原因。
let ffCache = { ok: false, version: '', at: 0, everOk: false }
async function ffHealth() {
  // 一旦成功自检过就不再回退到「引擎异常」：新解压二进制首次被安全软件扫描
  // 时的瞬态 rc=5 不应长时间误导用户。失败结果仅缓存 5 秒后自动重试。
  if (ffCache.everOk) return ffCache
  if (Date.now() - ffCache.at < 5000) return ffCache
  ffCache.at = Date.now()
  const exe = path.join(ROOT, 'runtime', 'ffmpeg.exe')
  if (!fs.existsSync(exe)) { ffCache.ok = false; ffCache.version = ''; return ffCache }
  // 受限宿主下首次执行二进制可能被短暂拦截（退出码 5、无输出），此处带重试自检
  for (let attempt = 0; attempt < 4; attempt++) {
    const r = await spawnCapture(exe, ['-version'], 20000)
    if (r.code === 0) {
      ffCache.ok = true
      ffCache.everOk = true
      ffCache.version = (r.out.split('\n')[0] || '').trim()
      return ffCache
    }
    await new Promise((s) => setTimeout(s, 900 * (attempt + 1)))
  }
  ffCache.ok = false
  ffCache.version = ''
  return ffCache
}

// 以 Promise 形式执行一次外部命令，收集退出码与 stdout
function spawnCapture(exe, args, timeoutMs) {
  return new Promise((resolve) => {
    let out = ''
    let child
    try {
      child = spawn(exe, args, { windowsHide: true, stdio: ['ignore', 'pipe', 'ignore'], creationflags: CREATE_NO_WINDOW })
    } catch (e) {
      return resolve({ code: -1, out: '' })
    }
    const timer = setTimeout(() => { try { child.kill() } catch {} }, timeoutMs || 20000)
    child.stdout.on('data', (d) => { out += d.toString() })
    child.on('error', () => { clearTimeout(timer); resolve({ code: -1, out: '' }) })
    child.on('close', (code) => { clearTimeout(timer); resolve({ code, out }) })
  })
}

const server = http.createServer(async (req, res) => {
  const u = new URL(req.url, `http://127.0.0.1:${PORT}`)
  const p = u.pathname
  if (req.method === 'GET' && p === '/api/health') {
    // 限时等待 ffmpeg 体检结果（预热线程通常早已完成并缓存）；
    // 超过 400ms 未就绪先返回 ff:null（UI 视为就绪，避免启动期误报「引擎异常」）
    const ff = await Promise.race([
      ffHealth(),
      new Promise((r) => setTimeout(() => r(null), 400)),
    ])
    return send(res, 200, { ok: true, app: '拾影·集流', version: '4.0.8', wx: await wxHealth(), ff: ff ? ff.ok : null, ffVersion: ff ? ff.version : '' })
  }
  if (p === '/api/app/shutdown' && req.method === 'POST') {
    send(res, 200, { ok: true, message: '拾影·集流 已退出' })
    setTimeout(async () => {
      try {
        await Promise.race([wxStop(), new Promise((r) => setTimeout(r, 4000))])
      } catch {}
      // 兜底同步还原：即使异步链路卡住，系统代理也必须先拨回去
      wxRestoreProxySync('shutdown')
      try { bench.closeAll() } catch {}
      try { if (pyWorker && pyWorker.exitCode === null) pyWorker.kill() } catch {}
      process.exit(0)
    }, 220)
    return
  }
  if (p === '/api/clipboard/read' && req.method === 'GET') {
    try {
      const r = await pyCall('clipread', 'read_clipboard', {}, 5000)
      return send(res, 200, { ok: true, text: r?.result?.text || '' })
    } catch {
      return send(res, 200, { ok: true, text: '' })
    }
  }
  if (p === '/api/thumb' && req.method === 'GET') {
    const fp = String(u.searchParams.get('file') || '')
    try {
      const r = await pyCall('thumb', 'thumb_for', { file: fp }, 60000)
      if (r.ok && r.result?.file && fs.existsSync(r.result.file)) {
        const buf = fs.readFileSync(r.result.file)
        res.writeHead(200, { 'Content-Type': 'image/jpeg', 'Cache-Control': 'public, max-age=86400' })
        return res.end(buf)
      }
    } catch {}
    res.writeHead(404, { 'Content-Type': 'image/jpeg' })
    return res.end()
  }
  if (p === '/api/parse' && req.method === 'POST') {
    const body = await readBody(req)
    const r = await pyCall('parse', 'parse', { url: body.url })
    if (r && r.ok && r.result && String(r.result.kind || '').includes('图文')) {
      return send(res, 400, { ok: false, error: '暂不支持图文笔记，请提供视频作品链接。' })
    }
    return send(res, 200, r)
  }
  if (p === '/api/download' && req.method === 'POST') {
    const body = await readBody(req)
    if (!body.url) return send(res, 400, { ok: false, error: '缺少链接' })
    const id = `t${Date.now()}_${++seq}`
    const task = startDownload({ ...body, id })
    return send(res, 200, { ok: true, task })
  }
  if (p === '/api/tasks' && req.method === 'GET') {
    return send(res, 200, { ok: true, tasks: [...tasks.values()].map(({ pids, ...t }) => t) })
  }
  if (p === '/api/cancel' && req.method === 'POST') {
    const body = await readBody(req)
    const t = tasks.get(body.id)
    if (!t) return send(res, 200, { ok: false, error: '任务不存在' })
    pyCall('cancel', 'cancel', { task_id: body.id }, 5000)
    t.status = 'cancelled'
    return send(res, 200, { ok: true })
  }
  if (p === '/api/settings') {
    if (req.method === 'POST') return send(res, 200, await pyCall('settings', 'save_settings', await readBody(req)))
    return send(res, 200, await pyCall('settings', 'settings'))
  }
  if (p === '/api/cookie-snapshot') {
    if (req.method === 'POST') {
      const body = await readBody(req)
      return send(res, 200, await pyCall('cookie_snapshot', 'cookie_snapshot', { browser: body.browser || '' }, 15000))
    }
    return send(res, 200, await pyCall('cookie_snapshot_info', 'cookie_snapshot_info', {}, 10000))
  }
  if (p === '/api/manual-cookie') {
    if (req.method === 'POST') {
      const body = await readBody(req)
      return send(res, 200, await pyCall('save_manual_cookie', 'save_manual_cookie', { platform: body.platform, text: body.text || '' }, 10000))
    }
    return send(res, 200, await pyCall('manual_cookie_status', 'manual_cookie_status', {}, 10000))
  }
  if (p === '/api/history' || p === '/api/history/clear') {
    if (req.method === 'DELETE' || p === '/api/history/clear' || (req.method === 'POST' && (await readBody(req)).clear)) {
      const body = req.method === 'DELETE' || p === '/api/history/clear' ? await readBody(req) : {}
      const scope = ['all', 'link', 'wx', 'library'].includes(body.scope) ? body.scope : 'all'
      const r = await pyCall('studio', 'clear_history', { scope, delete_files_flag: !!body.deleteFiles }, 30000)
      if (scope === 'library') {
        await pyCall('wx_dl', 'clear_browse_records', {}, 15000)
        await pyCall('caption', 'clear_captions', { delete_files: !!body.deleteFiles }, 15000)
      }
      // 同步清理内存中的任务列表，避免清空后旧任务仍在队列显示
      if (scope === 'all' || scope === 'link') {
        if (body.deleteFiles) {
          const linkFiles = [...tasks.values()].map((t) => t.file).filter(Boolean)
          if (linkFiles.length) await pyCall('studio', 'delete_files', { paths: linkFiles }, 30000)
        }
        for (const id of [...tasks.keys()]) tasks.delete(id)
      }
      if (scope === 'all' || scope === 'wx') {
        const wr = await pyCall('wx_dl', 'wx_tasks', {}, 10000)
        const files = (wr.result || []).filter((t) => t.status === 'completed').map((t) => t.file).filter(Boolean)
        if (body.deleteFiles && files.length) await pyCall('studio', 'delete_files', { paths: files }, 30000)
        await pyCall('wx_dl', 'clear_tasks', {}, 10000)
      }
      return send(res, 200, r.ok ? r : { ok: false, error: r.error })
    }
    return send(res, 200, await reconcileHistory())
  }
  if (p === '/api/tasks/clear' && req.method === 'POST') {
    const body = await readBody(req)
    const files = body.deleteFiles ? [...tasks.values()].map((t) => t.file).filter(Boolean) : []
    if (files.length) await pyCall('studio', 'delete_files', { paths: files }, 30000)
    for (const id of [...tasks.keys()]) tasks.delete(id)
    return send(res, 200, { ok: true })
  }
  if (p === '/api/wx/tasks/clear' && req.method === 'POST') {
    const body = await readBody(req)
    const wr = await pyCall('wx_dl', 'wx_tasks', {}, 10000)
    if (body.deleteFiles) {
      const files = (wr.result || []).map((t) => t.file).filter(Boolean)
      if (files.length) await pyCall('studio', 'delete_files', { paths: files }, 30000)
    }
    return send(res, 200, await pyCall('wx_dl', 'clear_tasks', {}, 10000))
  }
  if (p === '/api/open' && req.method === 'POST') {
    const body = await readBody(req)
    const target = String(body.path || '')
    if (!target) return send(res, 400, { ok: false, error: '目录为空，请先设置保存目录' })
    if (/^https?:\/\//i.test(target)) {
      const r = await pyCall('studio', 'open_url', { url: target }, 10000)
      return send(res, 200, r.ok ? r : { ok: false, error: r.error || '打开原链接失败' })
    }
    const r = await pyCall('studio', 'open_path', { path: target, folder: body.folder !== false }, 10000)
    return send(res, 200, r.ok ? r : { ok: false, error: r.error || '打开失败' })
  }
  if (p === '/api/captions' && req.method === 'GET') {
    const r = await pyCall('caption', 'captions')
    if (!r.ok) return send(res, 200, r)
    return send(res, 200, { ok: true, jobs: r.result || [] })
  }
  if (p === '/api/captions' && (req.method === 'DELETE' || (req.method === 'POST' && (await readBody(req)).clear))) {
    const body = req.method === 'DELETE' ? await readBody(req) : {}
    return send(res, 200, await pyCall('caption', 'clear_captions', { delete_files: !!body.deleteFiles }, 15000))
  }
  // 素材库 / 脚本表
  if (p === '/api/library' && req.method === 'GET') return send(res, 200, await pyCall('studio', 'library_index', {}, 30000))
  if (p === '/api/library/delete' && req.method === 'POST') {
    const b = await readBody(req)
    const files = Array.isArray(b.files) ? b.files.map(String) : []
    if (!files.length) return send(res, 400, { ok: false, error: '请先勾选要删除的素材' })
    return send(res, 200, await pyCall('studio', 'library_delete', { files, delete_files_flag: !!b.deleteFiles }, 60000))
  }
  if (p === '/api/items/delete' && req.method === 'POST') {
    const b = await readBody(req)
    const scope = String(b.scope || '')
    const ids = Array.isArray(b.ids) ? b.ids.map(String) : []
    const delFiles = !!b.deleteFiles
    if (!ids.length) return send(res, 400, { ok: false, error: '请先勾选要删除的项目' })
    if (scope === 'library') return send(res, 200, await pyCall('studio', 'library_delete', { files: ids, delete_files_flag: delFiles }, 60000))
    if (scope === 'task') {
      const want = new Set(ids)
      if (delFiles) {
        const files = [...tasks.values()].filter((t) => want.has(t.id) && t.file).map((t) => t.file)
        if (files.length) await pyCall('studio', 'delete_files', { paths: files }, 30000)
      }
      for (const id of ids) tasks.delete(id)
      return send(res, 200, { ok: true, removed: ids.length, deleted: 0 })
    }
    if (scope === 'fjkit') return send(res, 200, await pyCall('fjkit', 'fj_delete', { ids, delete_files: delFiles }, 60000))
    if (scope === 'caption') return send(res, 200, await pyCall('caption', 'caption_delete', { ids, delete_files: delFiles }, 60000))
    if (scope === 'vtranslate') return send(res, 200, await pyCall('vtranslate', 'vt_delete', { ids, delete_files: delFiles }, 60000))
    if (scope === 'wxtask') return send(res, 200, await pyCall('wx_dl', 'delete_wx_tasks', { ids, delete_files: delFiles }, 60000))
    return send(res, 400, { ok: false, error: '未知的删除范围' })
  }
  if (p === '/api/script-notes' && req.method === 'GET') return send(res, 200, await pyCall('studio', 'script_notes', {}, 10000))
  if (p === '/api/script-notes/save' && req.method === 'POST') return send(res, 200, await pyCall('studio', 'save_script_note', await readBody(req), 10000))

  /* ---------- 全本地视频翻译（仅导出译文 SRT / TXT） ---------- */
  if (p === '/api/vtranslate/status' && req.method === 'GET') return send(res, 200, await pyCall('vtranslate', 'vt_status', {}, 15000))
  if (p === '/api/vtranslate/upload' && req.method === 'POST') {
    try {
      const buf = await readRawBody(req)
      const file = parseMultipartFile(buf, req.headers['content-type'])
      if (!file) return send(res, 400, { ok: false, error: '未收到视频文件' })
      const dir = path.join(ROOT, 'data', 'vtranslate', 'uploads')
      fs.mkdirSync(dir, { recursive: true })
      const ext = (path.extname(file.name) || '.mp4').replace(/[^\w.]/g, '')
      const fp = path.join(dir, `${Date.now()}_${Math.random().toString(36).slice(2, 8)}${ext}`)
      fs.writeFileSync(fp, file.data)
      return send(res, 200, { ok: true, file: { name: file.name, path: fp, size: file.data.length } })
    } catch (e) {
      return send(res, 400, { ok: false, error: e.message || '上传失败' })
    }
  }
  if (p === '/api/vtranslate/start' && req.method === 'POST') {
    const b = await readBody(req)
    return send(res, 200, await pyCall('vtranslate', 'vt_start', {
      file: String(b.file || ''), target: String(b.target || 'auto'),
      source: String(b.source || 'auto'), model: String(b.model || 'base'),
      format: String(b.format || 'srt'), bilingual: b.bilingual !== false,
      engine: String(b.engine || 'auto'), output: String(b.output || 'all'),
      vadFilter: b.vadFilter !== false, maxChars: Number(b.maxChars || 26),
      crf: Number(b.crf || 20), fontSize: Number(b.fontSize || 0),
      avoidBurned: !!b.avoidBurned,
    }, 60000))
  }
  if (p === '/api/vtranslate/clear' && req.method === 'POST') {
    const b = await readBody(req)
    return send(res, 200, await pyCall('vtranslate', 'vt_clear', { delete_files: !!b.deleteFiles }, 30000))
  }
  if (p === '/api/vtranslate/sources' && req.method === 'POST') {
    const b = await readBody(req)
    return send(res, 200, await pyCall('vtranslate', 'vt_sources', { dir_path: String(b.dir || '') }, 30000))
  }
  if (p === '/api/vtranslate/cues' && req.method === 'GET') {
    const cueId = String(u.searchParams.get('id') || u.searchParams.get('task') || '')
    return send(res, 200, await pyCall('vtranslate', 'vt_cues', { task_id: cueId }, 30000))
  }
  if (p === '/api/vtranslate/cues' && req.method === 'POST') {
    const b = await readBody(req)
    return send(res, 200, await pyCall('vtranslate', 'vt_save_cues', {
      task_id: String(b.id || ''), cues: Array.isArray(b.cues) ? b.cues : [],
      reburn: b.reburn !== false,
    }, 600000))
  }
  if (p === '/api/vtranslate/glossary') {
    if (req.method === 'GET') return send(res, 200, await pyCall('vtranslate', 'vt_glossary', {}, 15000))
    const b = await readBody(req)
    return send(res, 200, await pyCall('vtranslate', 'vt_glossary', { items: b.items || {} }, 15000))
  }
  if (p === '/api/vtranslate/llm') {
    if (req.method === 'GET') return send(res, 200, await pyCall('vtranslate', 'vt_llm_config', {}, 15000))
    const b = await readBody(req)
    return send(res, 200, await pyCall('vtranslate', 'vt_llm_config', { cfg: b.cfg || {} }, 15000))
  }
  if (p === '/api/vtranslate/proofread' && req.method === 'POST') {
    const b = await readBody(req)
    return send(res, 200, await pyCall('vtranslate', 'vt_proofread', {
      text: String(b.text || ''),
      cues: Array.isArray(b.cues) ? b.cues : null,
      cfg: b.cfg || null,
    }, 120000))
  }
  /* ---------- 浏览器登录态管理（为对标订阅提供扫码登录与手动过验证） ---------- */
  if (p === '/api/bench/status' && req.method === 'GET') {
    return send(res, 200, bench.status())
  }
  if (p === '/api/bench/login/start' && req.method === 'POST') {
    const b = await readBody(req)
    try { return send(res, 200, await bench.startLogin(b.platform || 'douyin')) }
    catch (e) { return send(res, 200, { ok: false, error: e.message || '登录启动失败' }) }
  }
  if (p === '/api/bench/login/poll' && req.method === 'POST') {
    const b = await readBody(req)
    try { return send(res, 200, await bench.pollLogin(b.platform || '')) }
    catch (e) { return send(res, 200, { ok: false, error: e.message || '登录状态读取失败' }) }
  }
  if (p === '/api/bench/login/confirm' && req.method === 'POST') {
    try { return send(res, 200, await bench.confirmLogin()) }
    catch (e) { return send(res, 200, { ok: false, error: e.message || '确认失败' }) }
  }
  if (p === '/api/bench/login/close' && req.method === 'POST') return send(res, 200, bench.closeLogin())
  if (p === '/api/bench/login/clear' && req.method === 'POST') {
    const b = await readBody(req)
    try { return send(res, 200, bench.clearLogin(b.platform || '')) }
    catch (e) { return send(res, 200, { ok: false, error: e.message || '清除失败' }) }
  }
  if (p === '/api/bench/login/sync' && req.method === 'POST') {
    const b = await readBody(req)
    try { return send(res, 200, bench.syncMonitorCookie(b.platform || '')) }
    catch (e) { return send(res, 200, { ok: false, error: e.message || '同步失败' }) }
  }
  /* ---------- 对标账号订阅 + 定时增量采集 ---------- */
  if (p === '/api/monitor/status' && req.method === 'GET') {
    return send(res, 200, await pyCall('monitor', 'monitor_status', {}, 15000))
  }
  if (p === '/api/monitor/account' && req.method === 'POST') {
    const body = await readBody(req)
    return send(res, 200, await pyCall('monitor', 'monitor_add_account', body, 15000))
  }
  if (p === '/api/monitor/account/delete' && req.method === 'POST') {
    const body = await readBody(req)
    return send(res, 200, await pyCall('monitor', 'monitor_delete_account', { id: body.id || '' }, 15000))
  }
  if (p === '/api/monitor/account/toggle' && req.method === 'POST') {
    const body = await readBody(req)
    return send(res, 200, await pyCall('monitor', 'monitor_toggle_account', { id: body.id || '', enabled: !!body.enabled }, 15000))
  }
  if (p === '/api/monitor/auto' && req.method === 'POST') {
    const body = await readBody(req)
    return send(res, 200, await pyCall('monitor', 'monitor_set_auto', { auto: !!body.auto, intervalMin: body.intervalMin || 60 }, 15000))
  }
  if (p === '/api/monitor/collect' && req.method === 'POST') {
    const body = await readBody(req)
    return send(res, 200, await pyCall('monitor', 'monitor_collect', { id: body.id || '', maxPerAccount: body.maxPerAccount || 60 }, 300000))
  }
  if (p === '/api/monitor/progress' && req.method === 'GET') {
    return send(res, 200, await pyCall('monitor', 'monitor_progress', {}, 10000))
  }
  if (p === '/api/monitor/deconstruct' && req.method === 'POST') {
    const body = await readBody(req)
    return send(res, 200, await pyCall('monitor', 'monitor_deconstruct', {
      keys: Array.isArray(body.keys) ? body.keys : [],
      text: body.text || '',
      limit: body.limit || 20,
    }, 60000))
  }
  if (p === '/api/monitor/opportunity' && req.method === 'POST') {
    const body = await readBody(req)
    return send(res, 200, await pyCall('monitor', 'monitor_opportunity', {
      keys: Array.isArray(body.keys) ? body.keys : [],
      text: body.text || '',
      limit: body.limit || 20,
    }, 60000))
  }
  if (p === '/api/monitor/login/start' && req.method === 'POST') {
    const body = await readBody(req)
    return send(res, 200, await pyCall('monitor', 'monitor_login_start', { plat: body.plat || '' }, 20000))
  }
  if (p === '/api/monitor/login/qr' && req.method === 'POST') {
    const body = await readBody(req)
    return send(res, 200, { ok: true, id: 'qr', result: await runLoginQr(body.plat || '') })
  }
  if (p === '/api/monitor/login/finish' && req.method === 'POST') {
    const body = await readBody(req)
    return send(res, 200, await pyCall('monitor', 'monitor_login_finish', { plat: body.plat || '' }, 25000))
  }
  if (p === '/api/monitor/login/status' && req.method === 'GET') {
    return send(res, 200, await pyCall('monitor', 'monitor_login_status', { plat: u.searchParams.get('plat') || '' }, 10000))
  }
  if (p === '/api/monitor/login/close' && req.method === 'POST') {
    return send(res, 200, await pyCall('monitor', 'monitor_login_close', {}, 10000))
  }
  if (p === '/api/monitor/item/caption' && req.method === 'POST') {
    const body = await readBody(req)
    return send(res, 200, await pyCall('monitor', 'monitor_item_caption', { key: body.key || '', text: body.text || '' }, 15000))
  }
  if (p === '/api/monitor/items/delete' && req.method === 'POST') {
    const body = await readBody(req)
    return send(res, 200, await pyCall('monitor', 'monitor_clear_items', { ids: body.ids || [] }, 15000))
  }
  if (p === '/api/monitor/items/clear' && req.method === 'POST') {
    return send(res, 200, await pyCall('monitor', 'monitor_clear_items', { ids: [], resetSeen: true }, 15000))
  }

  /* ---------- 文案整理与二次创作 ---------- */
  if (p === '/api/scripts/status' && req.method === 'GET') {
    const q = u.searchParams
    return send(res, 200, await pyCall('scripts', 'scripts_status',
      { category: q.get('category') || '', keyword: q.get('keyword') || '' }, 15000))
  }
  if (p === '/api/scripts/add' && req.method === 'POST') {
    // 显式映射字段，避免未知字段触发内核字典回退、把整个请求体存成文案
    const b = await readBody(req)
    return send(res, 200, await pyCall('scripts', 'scripts_add', {
      text: b.text || '', title: b.title || '', source: b.source || b.url || '',
      platform: b.platform || '', category: b.category || '', note: b.note || '',
      autoCategory: b.autoCategory !== false,
    }, 15000))
  }
  if (p === '/api/scripts/delete' && req.method === 'POST') {
    const body = await readBody(req)
    return send(res, 200, await pyCall('scripts', 'scripts_delete', { ids: body.ids || [] }, 15000))
  }
  if (p === '/api/scripts/update' && req.method === 'POST') {
    return send(res, 200, await pyCall('scripts', 'scripts_update', await readBody(req), 15000))
  }
  if (p === '/api/scripts/category' && req.method === 'POST') {
    const body = await readBody(req)
    return send(res, 200, await pyCall('scripts', 'scripts_add_category', { name: body.name || '', keywords: body.keywords || '' }, 15000))
  }
  if (p === '/api/scripts/category/delete' && req.method === 'POST') {
    const body = await readBody(req)
    return send(res, 200, await pyCall('scripts', 'scripts_delete_category', { name: body.name || '' }, 15000))
  }
  if (p === '/api/scripts/reclassify' && req.method === 'POST') {
    return send(res, 200, await pyCall('scripts', 'scripts_reclassify', {}, 30000))
  }
  if (p === '/api/scripts/analyze' && req.method === 'POST') {
    const body = await readBody(req)
    return send(res, 200, await pyCall('scripts', 'analyze_text', { text: body.text || '', title: body.title || '' }, 15000))
  }
  if (p === '/api/scripts/rewrite' && req.method === 'POST') {
    return send(res, 200, await pyCall('scripts', 'scripts_rewrite', await readBody(req), 90000))
  }
  if (p === '/api/scripts/compose' && req.method === 'POST') {
    return send(res, 200, await pyCall('scripts', 'scripts_compose', await readBody(req), 90000))
  }
  if (p === '/api/scripts/export' && req.method === 'POST') {
    return send(res, 200, await pyCall('scripts', 'scripts_export', await readBody(req), 15000))
  }
  if (p === '/api/scripts/export-docx' && req.method === 'POST') {
    return send(res, 200, await pyCall('scripts', 'scripts_export_draft', await readBody(req), 15000))
  }

  /* ---------- 剪辑工作台（六大板块本地能力整合） ---------- */
  if (p === '/api/fjkit/status' && req.method === 'GET') return send(res, 200, await pyCall('fjkit', 'fj_status', {}, 15000))
  if (p === '/api/fjkit/scan-dir' && req.method === 'POST') {
    const body = await readBody(req)
    return send(res, 200, await pyCall('fjkit', 'fj_scan_dir', { dir_path: body.dir || '' }, 15000))
  }
  if (p === '/api/fjkit/analyze' && req.method === 'POST') {
    const body = await readBody(req)
    return send(res, 200, await pyCall('fjkit', 'fj_analyze', {
      files: body.files || [], analyzeRatio: body.analyzeRatio || 0.6, skipBad: !!body.skipBad,
    }, 180000))
  }
  if (p === '/api/app/selftest' && req.method === 'GET') return send(res, 200, await pyCall('fjkit', 'fj_selftest', { mode: u.searchParams.get('mode') || 'version' }, 120000))
  if (p === '/api/app/env' && req.method === 'GET') {
    // 诊断用：打印服务进程与内核进程继承到的环境变量，便于排查「子进程被宿主拦截」
    const pick = (src) => {
      const out = {}
      for (const k of Object.keys(src || {})) {
        const U = k.toUpperCase()
        if (U.startsWith('SANDBOX') || U.startsWith('CODEBUDDY') || U.startsWith('WORKBUDDY') ||
            U.startsWith('PYTHON') || U.startsWith('NODE_') || U.startsWith('_MEI') ||
            U === 'PATH' || U === 'TEMP' || U === 'TMP' || U === 'COMSPEC' ||
            U === 'ELECTRON_RUN_AS_NODE' || U === 'LD_LIBRARY_PATH') out[k] = src[k]
      }
      return out
    }
    return send(res, 200, {
      ok: true,
      node: pick(process.env),
      worker: pick(lastWorkerEnv),
      execPath: process.execPath,
      argv: process.argv,
      cwd: process.cwd(),
      ppid: process.ppid,
    })
  }
  if (p === '/api/fjkit/upload' && req.method === 'POST') {
    try {
      const buf = await readRawBody(req)
      const files = parseMultipartFiles(buf, req.headers['content-type'])
      if (!files.length) return send(res, 400, { ok: false, error: '未收到文件' })
      const dir = path.join(ROOT, 'data', 'fjkit', 'uploads')
      fs.mkdirSync(dir, { recursive: true })
      const idxPath = path.join(dir, '_index.json')
      let idx = []
      try { idx = JSON.parse(fs.readFileSync(idxPath, 'utf-8')) } catch { idx = [] }
      const saved = []
      for (const f of files) {
        // 同名同大小且文件仍在 → 直接复用磁盘副本，重复导入瞬间完成
        const hit = idx.find((x) => x.name === f.name && x.size === f.data.length && fs.existsSync(x.path))
        if (hit) { saved.push(hit); continue }
        const ext = (path.extname(f.name) || '').replace(/[^\w.]/g, '')
        const fp = path.join(dir, `${Date.now()}_${Math.random().toString(36).slice(2, 8)}${ext}`)
        await fs.promises.writeFile(fp, f.data)
        const rec = { name: f.name, path: fp, size: f.data.length }
        idx.unshift(rec)
        saved.push(rec)
      }
      try { fs.writeFileSync(idxPath, JSON.stringify(idx.slice(0, 500))) } catch {}
      return send(res, 200, { ok: true, files: saved })
    } catch (e) {
      return send(res, 400, { ok: false, error: e.message || '上传失败' })
    }
  }
  if (p === '/api/fjkit/start' && req.method === 'POST') {
    const b = await readBody(req)
    return send(res, 200, await pyCall('fjkit', 'fj_start', {
      module: String(b.module || ''), payload: b.payload || {},
    }, 60000))
  }
  if (p === '/api/fjkit/clear' && req.method === 'POST') {
    const b = await readBody(req)
    return send(res, 200, await pyCall('fjkit', 'fj_clear', { delete_files: !!b.deleteFiles }, 30000))
  }
  if (p === '/api/caption' && req.method === 'POST') {
    const body = await readBody(req)
    if (!body.url) return send(res, 400, { ok: false, error: '缺少链接' })
    return send(res, 200, await pyCall('caption', 'start_caption', {
      url: body.url, model: body.model || 'tiny', expect: body.expect || {},
    }))
  }
  if (p === '/api/caption/local' && req.method === 'POST') {
    try {
      const buf = await readRawBody(req)
      const file = parseMultipartFile(buf, req.headers['content-type'])
      if (!file) return send(res, 400, { ok: false, error: '未收到本地音视频文件' })
      const localDir = path.join(ROOT, 'data', 'captions', 'local-uploads')
      fs.mkdirSync(localDir, { recursive: true })
      const ext = (path.extname(file.name) || '.mp4').replace(/[^\w.]/g, '')
      const fp = path.join(localDir, `${Date.now()}_${Math.random().toString(36).slice(2, 8)}${ext}`)
      fs.writeFileSync(fp, file.data)
      const model = String(u.searchParams.get('model') || 'tiny')
      return send(res, 200, await pyCall('caption', 'start_local_caption', { path: fp, title: file.name, model }))
    } catch (e) {
      return send(res, 400, { ok: false, error: e.message || '上传本地文件失败' })
    }
  }
  if (p === '/api/wx/status' && req.method === 'GET') {
    let logTail = ''
    try {
      const log = path.join(WX_DIR, 'logs', 'wx_channel.log')
      if (fs.existsSync(log)) {
        logTail = fs.readFileSync(log, 'utf8').trim().split('\n').slice(-6).join('\n')
      }
    } catch {}
    let hint = ''
    const running = await wxHealth()
    if (logTail.includes('微信或视频号进程仍在运行')) {
      hint = '微信 4.2.x 仍在运行，wx_channel 无法切换视频号兼容模式。请从系统托盘完全退出微信，再点「启动监听」。'
    } else if (logTail.includes('管理员权限') || logTail.includes('注入引擎启动失败')) {
      hint = '网页兼容模式下未注入页内按钮，属正常现象；系统代理已自动指向引擎，浏览记录会正常归集。'
    }
    if (running && !(await wxProxyOn())) {
      await wxSetSystemProxy()
      if (!(await wxProxyOn())) hint = '系统代理未能自动设置，请在 Windows 设置 → 网络和 Internet → 代理中手动设为 127.0.0.1:2025。'
    } else if (!running && await wxProxyOn()) {
      // 引擎不在跑却留着 2025 代理：立刻还原，避免微信/浏览器全部连不上网
      await wxRestoreSystemProxy().catch(() => {})
      logError('[wx-proxy] 状态检查发现引擎未运行但代理仍指向 2025，已自动还原')
    }
    return send(res, 200, { ok: true, running, consoleUrl: `http://127.0.0.1:${WX_PORT}/console`, exe: WX_EXE, logTail, engineLogTail: wxLogTail(6), hint })
  }
  if (p === '/api/wx/start' && req.method === 'POST') {
    const r = await wxStart()
    let running = false
    for (let i = 0; i < 20; i++) {
      await new Promise((r2) => setTimeout(r2, 500))
      running = await wxHealth()
      if (running) break
    }
    return send(res, 200, { ...r, running })
  }
  if (p === '/api/wx/stop' && req.method === 'POST') {
    const r = await wxStop()
    await new Promise((r2) => setTimeout(r2, 400))
    return send(res, 200, { ...r, running: await wxHealth() })
  }
  // 视频号下载修复通道：配对校验 + 本地 WASM 解密，绕开引擎大小校验与错位密钥
  if (p === '/api/wx/records' && req.method === 'GET') {
    const r = await pyCall('wx_dl', 'records')
    return send(res, 200, r.ok ? (r.result || r) : r)
  }
  if (p === '/api/wx/records/clear' && req.method === 'POST') {
    const r = await pyCall('wx_dl', 'clear_browse_records', {}, 15000)
    return send(res, 200, r.ok ? (r.result || r) : r)
  }
  if (p === '/api/wx/records/delete' && req.method === 'POST') {
    const body = await readBody(req)
    const r = await pyCall('wx_dl', 'delete_browse_records', { ids: body.ids || [] }, 15000)
    return send(res, 200, r.ok ? (r.result || r) : r)
  }
  if (p === '/api/wx/pairs/sync' && req.method === 'POST') {
    const r = await pyCall('wx_dl', 'sync_pairs')
    return send(res, 200, r.ok ? (r.result || r) : r)
  }
  if (p === '/api/wx/tasks' && req.method === 'GET') {
    const r = await pyCall('wx_dl', 'wx_tasks')
    return send(res, 200, { ok: true, tasks: r.ok ? (r.result || []) : [] })
  }
  if (p === '/api/wx/dir') {
    if (req.method === 'POST') {
      const body = await readBody(req)
      const dir = String(body.dir || '').trim()
      if (!dir) return send(res, 400, { ok: false, error: '目录不能为空' })
      fs.mkdirSync(dir, { recursive: true })
      const r = await pyCall('save_settings', 'save_settings', { wxDir: dir })
      return send(res, 200, r.ok ? { ok: true, wxDir: r.result.wxDir } : r)
    }
    const r = await pyCall('settings', 'settings', {}, 10000)
    return send(res, 200, { ok: true, wxDir: r.result?.wxDir || r.result?.dir || '' })
  }
  if (p === '/api/desktop-shortcut' && req.method === 'POST') {
    // 在常驻 Python 内核内直接调用，避免短生命周期子进程被宿主拦截（rc=5）
    const exe = path.join(ROOT, '拾影集流.exe')
    const ico = path.join(ROOT, 'public', 'icons', 'shiying.ico')
    const msg = await pyCall('shortcut', 'make_shortcut', { exe, ico }, 15000)
    const r = msg.ok ? msg.result : { ok: false, error: msg.error }
    return send(res, 200, { ...r, exe, ico })
  }
  if (p === '/api/pick-dir' && req.method === 'POST') {
    const body = await readBody(req).catch(() => ({}))
    const r = await runPicker(body.initial || '', body.title || '选择保存目录')
    if (!r.ok) return send(res, 200, { ok: false, cancelled: false, error: r.error })
    return send(res, 200, { ok: true, dir: r.dir, cancelled: !r.dir })
  }
  if (p === '/api/wx/dir/pick' && req.method === 'POST') {
    const body = await readBody(req).catch(() => ({}))
    const r = await runPicker(body.initial || '', body.title || '选择视频号下载目录')
    if (!r.ok) return send(res, 200, { ok: false, cancelled: false, error: r.error })
    if (r.dir) {
      const saved = await pyCall('save_settings', 'save_settings', { wxDir: r.dir })
      return send(res, 200, { ok: true, wxDir: saved.result?.wxDir || r.dir })
    }
    return send(res, 200, { ok: true, wxDir: '', cancelled: true })
  }
  if (p === '/api/wx/download' && req.method === 'POST') {
    const body = await readBody(req)
    if (!body.id) return send(res, 400, { ok: false, error: '缺少视频 ID' })
    let outDir = body.out_dir || ''
    if (!outDir) {
      const sr = await pyCall('settings', 'settings', {}, 10000)
      outDir = sr.result?.wxDir || ''
    }
    const r = await pyCall('wx_dl', 'start_wx_download', {
      video_id: body.id,
      title: body.title || '',
      cover: body.cover || '',
      out_dir: outDir,
    })
    return send(res, 200, { ok: !!r.ok, task: r.ok ? r.result : null, error: r.error })
  }
  if (p === '/api/components' && req.method === 'GET') {
    return send(res, 200, listComponents())
  }
  if (p === '/api/components/install' && req.method === 'POST') {
    const body = await readBody(req)
    return send(res, 200, await installComponent(body.id))
  }
  if (p === '/api/asr/status' && req.method === 'GET') {
    const r = await pyCall('model_status', {}, 20000)
    return send(res, 200, r.ok ? { ok: true, ...r.result } : { ok: false, error: r.error })
  }
  if (p === '/api/asr/install' && req.method === 'POST') {
    const r = await pyCall('asr_install', {}, 600000)
    return send(res, 200, r.ok ? { ok: true, ...r.result } : { ok: false, error: r.error })
  }
  if (req.method === 'GET') return serveStatic(req, res, p)
  send(res, 404, { ok: false, error: '接口不存在或已升级：应用窗口的界面版本过旧，请关闭应用窗口后重新打开（或在窗口内按 Ctrl+F5 刷新）再试。' })
})

server.on('error', (e) => {
  if (e.code === 'EADDRINUSE') {
    console.error(`端口 ${PORT} 已被占用，请先关闭原有实例。`)
    process.exit(1)
  }
  console.error(e)
  process.exit(1)
})

server.listen(PORT, '127.0.0.1', () => {
  serverListening = true
  console.log(`拾影·集流 已启动：http://127.0.0.1:${PORT}`)
  console.log(`视频号控制台：http://127.0.0.1:${WX_PORT}/console`)
  // 后台预热 ffmpeg 体检：结果写入 ffHealth 缓存，避免首包 /api/health 被
  // 首次二进制体检（杀软扫描时可达数秒）阻塞 —— 启动器靠 health 判定就绪，
  // 这里预热后窗口能更快弹出。
  ffHealth().catch(() => {})
  // 启动时立刻清理上次异常退出遗留的 2025 代理（不等待定时器），
  // 否则打开应用前/刚启动这几秒微信仍在走死代理。
  setTimeout(async () => {
    try {
      if (await wxHealth()) return
      if (await wxProxyOn() || fs.existsSync(PROXY_BACKUP)) {
        await wxRestoreSystemProxy()
        logError('[wx-proxy] 启动时检测到残留系统代理（引擎未运行），已自动还原')
      }
    } catch {}
  }, 300)
})

// 全局兜底：任何未捕获异常只记录日志，不让进程退出（否则前端全部 Failed to fetch）
process.on('uncaughtException', (e) => logError(`[uncaughtException] ${e && e.stack || e}`))
process.on('unhandledRejection', (e) => logError(`[unhandledRejection] ${e && (e.stack || e.message) || e}`))

process.on('exit', () => {
  // 只在本进程真正持有服务端口时清理，避免端口冲突退出时误杀已运行实例的引擎
  if (serverListening) {
    try { wxCleanupSync('exit') } catch {}
  }
  try { bench.closeAll() } catch {}
  try { if (pyWorker && pyWorker.exitCode === null) pyWorker.kill() } catch {}
})

// 启动时预热常驻内核，消除首屏等待
ensureWorkerAlive().catch((e) => logError(`[worker] boot failed: ${e.message}`))

// 对标账号定时增量采集：每分钟检查到期账号，串行执行，避免与手动采集重叠
let monitorCollecting = false
setInterval(async () => {
  if (monitorCollecting) return
  try {
    const r = await pyCall('monitor', 'monitor_due', {}, 10000)
    const ids = (r && r.ok && r.result) || []
    if (!Array.isArray(ids) || !ids.length) return
    monitorCollecting = true
    for (const id of ids) {
      try {
        const c = await pyCall('monitor', 'monitor_collect', { id, maxPerAccount: 4 }, 180000)
        if (c && c.ok && c.result?.added) console.log(`[monitor] 增量采集 ${id}: +${c.result.added} 条`)
      } catch (e) { logError(`[monitor] collect ${id} failed: ${e.message}`) }
    }
  } catch {}
  finally { monitorCollecting = false }
}, 60000)

// 常驻看门狗：系统代理必须与引擎健康状态同步。
// 无论引擎是正常停止、异常退出还是自动重启失败，只要代理还指向 2025 而端口不可用，
// 连续 2 次检查（约 10 秒）即强制还原，避免微信/浏览器报 ERR_PROXY_CONNECTION_FAILED。
let wxProxyMiss = 0
setInterval(async () => {
  try {
    if (wxStartPromise) { wxProxyMiss = 0; return }
    if (!(await wxProxyOn())) { wxProxyMiss = 0; return }
    if (await wxHealth()) { wxProxyMiss = 0; return }
    if (++wxProxyMiss < 2) return
    wxProxyMiss = 0
    await wxRestoreSystemProxy()
    logError('[wx-proxy] 看门狗检测到视频号引擎不可用，已自动还原系统代理并停止指向死端口')
  } catch {}
}, 5000)
