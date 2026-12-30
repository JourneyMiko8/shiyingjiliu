import { useEffect, useRef, useState } from 'react'
import { api, type BenchStatus } from './api'

const PLAT_LIST = [
  { id: 'douyin', label: '抖音' },
]

export default function BenchPanel() {
  const [open, setOpen] = useState(false)
  const [st, setSt] = useState<BenchStatus | null>(null)
  const [plat, setPlat] = useState('douyin')
  const [qr, setQr] = useState('')
  const [qrHint, setQrHint] = useState('')
  const [busy, setBusy] = useState('')
  const [msg, setMsg] = useState('')
  const pollRef = useRef<number | null>(null)

  const refresh = async () => {
    try { setSt(await api.benchStatus()) } catch (e) { setMsg((e as Error).message) }
  }

  useEffect(() => { refresh() }, [])
  useEffect(() => {
    if (!open) return
    refresh()
    return () => { if (pollRef.current) window.clearInterval(pollRef.current) }
  }, [open])

  const stopQrPoll = () => {
    if (pollRef.current) { window.clearInterval(pollRef.current); pollRef.current = null }
  }

  const doLogin = async () => {
    setBusy('login'); setMsg(''); setQr(''); setQrHint('正在打开登录窗口…')
    try {
      const r = await api.benchLoginStart(plat)
      if (!r.ok) throw new Error(r.error || '登录窗口启动失败')
      setQrHint(r.hint || '请用 App 扫码或在窗口内手动过验证')
      stopQrPoll()
      pollRef.current = window.setInterval(async () => {
        try {
          const q = await api.benchLoginPoll(plat)
          if (q.qr) setQr(q.qr)
          if (q.hint) setQrHint(q.hint)
          if (q.done) {
            stopQrPoll(); setBusy(''); setQr('')
            setMsg(q.error || (q.loggedIn ? `${PLAT_LIST.find((p) => p.id === plat)?.label}登录态已保存` : '登录窗口已关闭'))
            refresh()
          }
        } catch (e) { stopQrPoll(); setBusy(''); setMsg((e as Error).message) }
      }, 2000)
    } catch (e) { setBusy(''); setQr(''); setQrHint(''); setMsg((e as Error).message) }
  }

  const cancelLogin = async () => {
    stopQrPoll(); setBusy(''); setQr(''); setQrHint('')
    try { await api.benchLoginClose() } catch {}
    refresh()
  }

  const doSync = async () => {
    setBusy('sync'); setMsg('')
    try {
      const r = await api.benchLoginSync(plat)
      if (!r.ok) throw new Error(r.error || '同步失败')
      setMsg(r.hint || '已同步到对标账号订阅')
    } catch (e) { setMsg((e as Error).message) }
    finally { setBusy('') }
  }

  const doClear = async () => {
    setBusy('clear'); setMsg('')
    try { await api.benchLoginClear(plat); setMsg('已清除登录态') }
    catch (e) { setMsg((e as Error).message) }
    finally { setBusy(''); refresh() }
  }

  const cur = st?.platforms?.[plat]
  return (
    <section className="card" style={{ marginTop: 16 }}>
      <div className="card-head">
        <h2>登录态与验证辅助</h2>
        <span>为「对标账号订阅」提供抖音扫码登录与手动过验证；采集请使用下方「找对标」入口</span>
        <div className="head-ops">
          <button className="btn btn-ghost btn-sm" onClick={() => { setOpen(!open); if (open) stopQrPoll() }}>
            {open ? '收起' : '展开使用'}
          </button>
        </div>
      </div>
      {open && (
        <div className="card-body">
          {!st ? (
            <div className="empty"><strong>正在检测浏览器…</strong></div>
          ) : !st.browserReady ? (
            <div className="empty"><strong>浏览器不可用</strong><small>需要本机 Chrome 或 Edge，以及项目内置 playwright-core</small></div>
          ) : (
            <>
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
                {PLAT_LIST.map((p) => {
                  const info = st.platforms?.[p.id]
                  return (
                    <button key={p.id} className={plat === p.id ? 'btn btn-sm' : 'btn btn-ghost btn-sm'}
                      onClick={() => { stopQrPoll(); setPlat(p.id) }}>
                      {p.label}{info?.loggedIn ? ' · 已登录' : ''}
                    </button>
                  )
                })}
                <span style={{ marginLeft: 'auto', fontSize: 12, color: 'var(--muted)' }}>
                  {cur?.loggedIn ? `登录态已保存（${cur.keys.length} 项）` : '尚未保存登录态'}
                </span>
              </div>

              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 12, alignItems: 'center' }}>
                <button className="btn btn-sm" disabled={!!busy} onClick={doLogin}>扫码登录 / 手动过验证</button>
                {busy === 'login' && (
                  <>
                    <button className="btn btn-ghost btn-sm" onClick={async () => {
                      stopQrPoll(); setBusy(''); setQr(''); setQrHint('')
                      try {
                        const r = await api.benchLoginConfirm()
                        setMsg(r.error || (r.loggedIn ? '登录态已保存' : '已保存当前会话，若未扫码可能无法采集'))
                      } catch (e) { setMsg((e as Error).message) }
                      refresh()
                    }}>确认已登录</button>
                    <button className="btn btn-ghost btn-sm" onClick={cancelLogin}>取消</button>
                  </>
                )}
                {cur?.canSyncMonitor && <button className="btn btn-ghost btn-sm" disabled={!!busy} onClick={doSync}>同步登录态给订阅</button>}
                {cur?.hasSession && <button className="btn btn-ghost btn-sm" disabled={!!busy} onClick={doClear}>清除登录态</button>}
                <small style={{ color: 'var(--muted)' }}>登录态保存在本机；遇平台验证时可在可见窗口手动处理后保存（目前仅支持抖音，其他平台暂无采集链路）</small>
              </div>

              {qr && (
                <div style={{ marginTop: 12, padding: 12, border: '1px solid var(--line)', borderRadius: 12, display: 'flex', gap: 16, alignItems: 'center', flexWrap: 'wrap' }}>
                  <img src={qr} alt="登录二维码" style={{ width: 148, height: 148, borderRadius: 8, background: '#fff' }} />
                  <div style={{ fontSize: 13, lineHeight: 1.8 }}>
                    <strong>{qrHint || '请用 App 扫码'}</strong>
                    <div style={{ color: 'var(--muted)' }}>扫码后会自动保存登录态并关闭窗口；也可直接在弹出的浏览器窗口里完成验证。</div>
                    <button className="btn btn-ghost btn-sm" style={{ marginTop: 6 }} onClick={cancelLogin}>取消登录</button>
                  </div>
                </div>
              )}

              {msg && <div style={{ marginTop: 10, fontSize: 12.5, color: 'var(--accent)' }}>{msg}</div>}
            </>
          )}
        </div>
      )}
    </section>
  )
}
