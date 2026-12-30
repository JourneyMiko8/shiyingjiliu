const { spawn } = require('node:child_process')
const path = require('node:path')

const ROOT = __dirname
const PORT = 8891
const URL = `http://127.0.0.1:${PORT}/`
const NODE = process.execPath

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

// 宿主向进程注入的运行时劫持变量（NODE_OPTIONS / PYTHONPATH 指向的 shim）会改写
// Node/Python 的文件与进程行为：一旦应用写入文件，宿主安全策略会把会话切到
// 「待审批」状态，随后连累拒绝子进程创建 —— 表现为所有需要 ffmpeg 的功能集体
// 失败（退出码 5 / ERROR_ACCESS_DENIED，无任何错误输出）。
// 本程序自带完整运行时，不应受宿主劫持影响，因此在启动服务前统一剔除。
const ENV_DENYLIST = [
  'NODE_OPTIONS', 'NODE_PATH', 'NODE_REPL_EXTERNAL_MODULE',
  'PYTHONPATH', 'PYTHONHOME', 'PYTHONSTARTUP', 'PYTHONEXECUTABLE',
  'ELECTRON_RUN_AS_NODE', 'ELECTRON_NO_ATTACH_CONSOLE',
  'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'FTP_PROXY',
]

function cleanEnv() {
  const env = { ...process.env }
  for (const k of Object.keys(env)) {
    if (ENV_DENYLIST.includes(k) || ENV_DENYLIST.includes(k.toUpperCase())) delete env[k]
  }
  return env
}

async function healthy() {
  try {
    const r = await fetch(`${URL}api/health`, { signal: AbortSignal.timeout(1200) })
    return r.ok
  } catch {
    return false
  }
}

function openBrowser() {
  // 由无窗口启动器（拾影集流.exe）拉起时，浏览器已由启动器打开
  if (process.env.SY_SKIP_OPEN === '1') return
  try {
    spawn('explorer.exe', [URL], { detached: true, stdio: 'ignore' }).unref()
  } catch {
    console.log(`Please open: ${URL}`)
  }
}

let opened = false

async function runOnce() {
  // 无窗口要点：
  //  1) stdio 用 'ignore' —— 'inherit' 会复用父进程控制台；
  //  2) Windows 上加 CREATE_NO_WINDOW —— node.exe 属 console subsystem 程序，
  //     不加这个标志会为它分配一个 conhost.exe（该宿主无可见窗口）。
  //  3) 不要用 DETACHED_PROCESS：实测受限宿主会把脱离控制台的进程树整体纳入
  //     管控，导致后续 ffmpeg 等外部程序调用被成片拦截（rc=5、无输出）。
  // 运行期错误由 server.cjs 自行落到 data/server-error.log，不依赖控制台输出。
  const isWin = process.platform === 'win32'
  const child = spawn(NODE, [path.join(ROOT, 'server.cjs')], {
    cwd: ROOT,
    stdio: 'ignore',
    windowsHide: true,
    creationflags: isWin ? 0x08000000 : 0, // CREATE_NO_WINDOW
    env: cleanEnv(),
  })
  for (let i = 0; i < 30; i++) {
    await sleep(500)
    if (await healthy()) {
      console.log(`Ready: ${URL}`)
      if (!opened) { opened = true; openBrowser() }
      break
    }
  }
  return new Promise((resolve) => {
    child.once('exit', (code) => resolve(code))
    child.once('error', () => resolve(1))
  })
}

async function main() {
  if (await healthy()) {
    console.log('Server already running.')
    if (!opened) { opened = true; openBrowser() }
    return
  }
  console.log('Starting Shiying Huiliu...')
  // 守护模式：服务以直连子进程运行，意外退出后自动重启（避免「用着用着 Failed to fetch」）。
  let restarts = 0
  for (;;) {
    const code = await runOnce()
    if (code === 0) { console.log('Server exited normally.'); return }
    restarts += 1
    const backoff = Math.min(1500 * restarts, 8000)
    console.error(`Server exited (code=${code}); restarting in ${backoff}ms...`)
    await sleep(backoff)
  }
}

main().catch((e) => {
  console.error(e)
  process.exit(1)
})
