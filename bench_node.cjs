/* 拾影·集流 | 浏览器登录态管理（全自研，独立模块）
 * 为「对标账号订阅」提供扫码登录、可见窗口手动过验证与登录态同步。
 * 仅使用项目已有 playwright-core + 本机 Chrome/Edge；作品采集统一走原有订阅引擎。
 * 数据独立存放 data/bench/，不改动 data/monitor/ 的业务数据。
 */
const fs = require('node:fs')
const path = require('node:path')

const ROOT = __dirname
const DATA = path.join(ROOT, 'data', 'bench')
const SESS_DIR = path.join(DATA, 'sessions')
const CK_DIR = path.join(DATA, 'cookies')
for (const d of [DATA, SESS_DIR, CK_DIR]) {
  try { fs.mkdirSync(d, { recursive: true }) } catch {}
}

const PLATFORMS = {
  douyin: { label: '抖音', loginUrl: 'https://creator.douyin.com/', cookieKeys: ['sessionid', 'sid_tt', 'passport_csrf_token'], monitorCookie: true },
  kuaishou: { label: '快手', loginUrl: 'https://cp.kuaishou.com/', cookieKeys: ['kuaishou.server.web_st', 'userId', 'kuaishou.server.web_ph'], monitorCookie: false },
  xhs: { label: '小红书', loginUrl: 'https://creator.xiaohongshu.com/', cookieKeys: ['web_session', 'a1', 'gid'], monitorCookie: false },
  bilibili: { label: '哔哩哔哩', loginUrl: 'https://passport.bilibili.com/login', cookieKeys: ['SESSDATA', 'bili_jct'], monitorCookie: false },
}

const BROWSERS = [
  'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
  'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
  'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe',
  'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
]

function browserExe() {
  return BROWSERS.find((p) => fs.existsSync(p)) || ''
}

function playwright() {
  try { return require(path.join(ROOT, 'node_modules', 'playwright-core')) } catch { return null }
}

function readJson(file, fallback) {
  try { return JSON.parse(fs.readFileSync(file, 'utf8')) } catch { return fallback }
}
function writeJson(file, value) {
  try { fs.writeFileSync(file, JSON.stringify(value, null, 2), 'utf8') } catch {}
}

const sessionFile = (plat) => path.join(SESS_DIR, `${plat}.json`)
const cookieFile = (plat) => path.join(CK_DIR, `${plat}.txt`)

function loadState(plat) {
  const f = sessionFile(plat)
  if (!fs.existsSync(f)) return null
  const st = readJson(f, null)
  if (!st || !Array.isArray(st.cookies) || !st.cookies.length) return null
  return st
}

function cookiesToText(cookies, domainKey) {
  const pairs = (cookies || [])
    .filter((c) => !domainKey || String(c.domain || '').includes(domainKey))
    .map((c) => `${c.name}=${c.value}`)
  return pairs.join('; ')
}

function cookieKeys(cookies) {
  return [...new Set((cookies || []).map((c) => c.name))]
}

function isLoggedIn(plat, state) {
  const p = PLATFORMS[plat]
  if (!p || !state) return false
  const keys = new Set(cookieKeys(state.cookies))
  return p.cookieKeys.some((k) => keys.has(k))
}

function saveLoginState(plat, state) {
  writeJson(sessionFile(plat), state)
  const p = PLATFORMS[plat]
  const domainKey = plat === 'xhs' ? 'xiaohongshu.com' : plat === 'douyin' ? 'douyin.com' : plat === 'kuaishou' ? 'kuaishou.com' : 'bilibili.com'
  const text = cookiesToText(state.cookies, domainKey)
  try { fs.writeFileSync(cookieFile(plat), text, 'utf8') } catch {}
  // 登录成功后自动同步给对标订阅（此前需要用户手动点「同步登录态给订阅」，容易漏）
  if (p && p.monitorCookie && isLoggedIn(plat, state)) {
    try {
      const dir = path.join(ROOT, 'data', 'monitor', 'cookies')
      fs.mkdirSync(dir, { recursive: true })
      fs.writeFileSync(path.join(dir, `${plat}.txt`), text, 'utf8')
    } catch {}
  }
  return { ok: true, loggedIn: isLoggedIn(plat, state), keys: cookieKeys(state.cookies), cookieLen: text.length }
}

function status() {
  const exe = browserExe()
  const pw = playwright()
  const platforms = {}
  for (const [id, p] of Object.entries(PLATFORMS)) {
    const st = loadState(id)
    platforms[id] = {
      label: p.label,
      loggedIn: isLoggedIn(id, st),
      keys: st ? cookieKeys(st.cookies) : [],
      hasSession: !!st,
      canSyncMonitor: !!p.monitorCookie && isLoggedIn(id, st),
    }
  }
  return {
    ok: true,
    browserReady: !!exe && !!pw,
    browser: exe,
    platforms,
    login: loginTask ? { active: true, platform: loginTask.platform } : null,
  }
}

let loginTask = null

async function openBrowser() {
  const pw = playwright()
  const exe = browserExe()
  if (!pw || !exe) throw new Error('未找到 Chrome / Edge 或 playwright-core，无法启动登录窗口')
  return pw.chromium.launch({
    executablePath: exe,
    headless: false,
    args: ['--no-first-run', '--no-default-browser-check', '--disable-sync', '--window-position=960,120', '--window-size=900,700'],
  })
}

async function findQr(page) {
  return page.evaluate(() => {
    const valid = (src) => typeof src === 'string' && (src.startsWith('data:image/png;base64,') || src.startsWith('data:image/jpeg;base64,')) && src.length > 400
    const frames = [document, ...[...document.querySelectorAll('iframe')].map((f) => { try { return f.contentDocument } catch { return null } }).filter(Boolean)]
    for (const doc of frames) {
      for (const img of doc.querySelectorAll('img')) {
        if (!valid(img.src || '')) continue
        const r = img.getBoundingClientRect()
        if (r.width >= 80 && r.height >= 80 && r.width <= 360 && r.height <= 360) return img.src
      }
      for (const cv of doc.querySelectorAll('canvas')) {
        const r = cv.getBoundingClientRect()
        if (r.width >= 80 && r.height >= 80 && r.width <= 360 && r.height <= 360) {
          try { return cv.toDataURL('image/png') } catch {}
        }
      }
    }
    return ''
  }).catch(() => '')
}

async function startLogin(platform) {
  const p = PLATFORMS[platform]
  if (!p) throw new Error('不支持的平台，仅支持抖音 / 快手 / 小红书 / 哔哩哔哩')
  if (loginTask) closeLogin()
  const browser = await openBrowser()
  const ctx = await browser.newContext({ viewport: { width: 900, height: 700 } })
  const page = await ctx.newPage()
  await page.goto(p.loginUrl, { waitUntil: 'domcontentloaded', timeout: 30000 }).catch(() => {})
  const before = new Set(cookieKeys(await ctx.cookies()))
  loginTask = { platform, browser, ctx, page, before, qr: '', loggedIn: false, done: false, started: Date.now(), readyAt: Date.now() + 8000, error: '' }
  browser.on('disconnected', () => { if (loginTask && loginTask.browser === browser) loginTask.done = true })
  return { ok: true, platform, label: p.label, hint: `已打开${p.label}登录窗口，请用 App 扫码或在窗口内手动过验证；完成后会自动保存登录态` }
}

async function pollLogin(platform) {
  const t = loginTask
  if (!t || (platform && t.platform !== platform)) return { ok: false, error: '当前没有进行中的登录会话' }
  if (t.done || !t.browser.isConnected()) {
    loginTask = null
    return { ok: true, done: true, loggedIn: false, qr: '', hint: '登录窗口已关闭' }
  }
  const qr = await findQr(t.page)
  if (qr) t.qr = qr
  // 匿名打开创作者页也会写入 sessionid 等 cookie，不能仅凭 cookie 判定登录成功。
  // 要求：已过加载冷却期 + 关键 cookie 增长 + 二维码消失 + 页面出现头像/身份元素
  let identity = false
  if (Date.now() > t.readyAt && !qr) {
    identity = await t.page.evaluate(() => !!document.querySelector(
      'img[src*="avatar"], [class*="avatar"], [class*="user-info"], [class*="userInfo"], [class*="account-info"]'
    )).catch(() => false)
  }
  const cookies = await t.ctx.cookies().catch(() => [])
  const keys = new Set(cookieKeys(cookies))
  const hits = PLATFORMS[t.platform].cookieKeys.filter((k) => keys.has(k)).length
  // 抖音：sessionid / sessionid_ss / sid_tt 值长于 10 即为真实登录态（匿名页只写
  // csrf_session_id 等游客 Cookie）。旧逻辑还额外要求页面出现 avatar 元素且二维码
  // 消失才自动保存，头像选择器经常匹配不上，导致「扫码成功却保存不上」。
  const strongLogin = cookies.some((c) =>
    (c.name === 'sessionid' || c.name === 'sessionid_ss' || c.name === 'sid_tt') &&
    String(c.value || '').length > 10)
  if (strongLogin) {
    const saved = await confirmLogin()
    return { ok: true, done: true, qr: '', ...saved, hint: `${PLATFORMS[t.platform].label}登录态已保存并同步给对标订阅` }
  }
  const grew = keys.size > t.before.size + 1
  if (identity && hits >= 1 && grew) {
    const saved = await confirmLogin()
    return { ok: true, done: true, qr: '', ...saved, hint: `${PLATFORMS[t.platform].label}登录态已保存并同步给对标订阅` }
  }
  if (Date.now() - t.started > 600000) {
    try { await t.browser.close() } catch {}
    loginTask = null
    return { ok: true, done: true, loggedIn: false, qr: '', error: '扫码等待超时，请重试' }
  }
  return { ok: true, done: false, loggedIn: false, qr: t.qr, hint: t.qr ? '请用 App 扫描二维码；若已扫码可点「确认已登录」' : '正在等待二维码出现，请稍候…' }
}

async function confirmLogin() {
  const t = loginTask
  if (!t) throw new Error('当前没有进行中的登录会话')
  const state = await t.ctx.storageState().catch(() => null)
  const saved = state ? saveLoginState(t.platform, state) : { ok: false, loggedIn: false, error: '登录态导出失败' }
  try { await t.browser.close() } catch {}
  loginTask = null
  return saved
}

function closeLogin() {
  const t = loginTask
  loginTask = null
  if (t) { try { t.browser.close() } catch {} }
  return { ok: true }
}

function clearLogin(platform) {
  if (!PLATFORMS[platform]) throw new Error('未知平台')
  try { fs.unlinkSync(sessionFile(platform)) } catch {}
  try { fs.unlinkSync(cookieFile(platform)) } catch {}
  return { ok: true, platform }
}

function syncMonitorCookie(platform) {
  if (platform !== 'douyin') throw new Error('内置对标订阅当前仅支持抖音登录态同步；其他平台暂不可同步')
  const st = loadState(platform)
  if (!isLoggedIn(platform, st)) throw new Error('尚未登录该平台，请先扫码')
  const text = cookiesToText(st.cookies, 'douyin.com')
  const dir = path.join(ROOT, 'data', 'monitor', 'cookies')
  fs.mkdirSync(dir, { recursive: true })
  fs.writeFileSync(path.join(dir, `${platform}.txt`), text, 'utf8')
  return { ok: true, platform, bytes: Buffer.byteLength(text, 'utf8'), hint: '已同步抖音登录态到「对标账号订阅」，可直接采集' }
}

function closeAll() { closeLogin() }

module.exports = {
  PLATFORMS, status, startLogin, pollLogin, confirmLogin, closeLogin, clearLogin, syncMonitorCookie, closeAll,
}
