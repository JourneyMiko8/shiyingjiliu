import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api } from './api'
import type { MonitorDeconstruct, MonitorOpportunity, MonitorState, ScriptsState } from './api'
import BenchPanel from './BenchPanel'
import {
  formatDuration, formatSize, platformLabel, PLATFORM_ORDER,
  type CaptionJob, type ClearScope, type ComponentsState, type Cue, type FjState, type Format, type HistoryItem, type LibraryItem, type LibraryState,
  type Page, type Parsed, type Settings, type Task, type Theme,
  type VTranslateState, type VtSourceFile, type WxRecord,
} from './model'

// 相同分辨率/未知清晰度的多个条目只展示一档，避免画质列表刷屏
function dedupeFormatIndices(formats: Format[]): number[] {
  const seen = new Map<string, number>()
  formats.forEach((f, i) => {
    const key = f.height ? `${f.height}x${f.width}_${f.ext}` : `unknown_${f.ext}`
    const prev = seen.get(key)
    if (prev === undefined || (f.size || 0) > (formats[prev].size || 0)) seen.set(key, i)
  })
  return Array.from(seen.values()).sort((a, b) => a - b)
}

type DraftBlock = { type: 'section' | 'item' | 'p'; title?: string; text: string }

// 与后端 docx_out.parse_draft 保持同一套分节语义，用于二创稿精排预览
function parseDraftBlocks(raw: string): DraftBlock[] {
  const text = (raw || '').replace(/\r\n/g, '\n').trim()
  if (!text) return []
  const blocks: DraftBlock[] = []
  const secRe = /^【([^】]{1,24})】\s*(.*)$/
  let buf: string[] = []
  const flush = () => {
    if (!buf.length) return
    const joined = buf.join('\n').trim()
    buf = []
    if (!joined) return
    for (const chunk of joined.split(/\n\s*\n/)) {
      const lines = chunk.split('\n').map((l) => l.trim()).filter(Boolean)
      if (!lines.length) continue
      for (const line of lines) {
        const m = line.match(/^\d+[.、]\s*(.+)$/)
        if (m) blocks.push({ type: 'item', text: m[1] })
        else if (line.startsWith('• ')) blocks.push({ type: 'item', text: line.slice(2).trim() })
        else blocks.push({ type: 'p', text: line })
      }
    }
  }
  for (const line of text.split('\n')) {
    const m = line.trim().match(secRe)
    if (m) {
      flush()
      blocks.push({ type: 'section', title: m[1].trim(), text: (m[2] || '').trim() })
    } else {
      buf.push(line)
    }
  }
  flush()
  return blocks
}

function CoverImg({ src, className, phClass, iconSize = 20 }: {
  src?: string; className: string; phClass: string; iconSize?: number
}) {
  const [broken, setBroken] = useState(false)
  useEffect(() => { setBroken(false) }, [src])
  if (!src || broken) {
    return <div className={phClass}><Icon name="film" size={iconSize} /></div>
  }
  return <img className={className} src={src} alt="" referrerPolicy="no-referrer" onError={() => setBroken(true)} />
}

function Icon({ name, size = 18 }: { name: string; size?: number }) {
  const common = { width: size, height: size, viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', strokeWidth: 1.8, strokeLinecap: 'round' as const, strokeLinejoin: 'round' as const }
  switch (name) {
    case 'link': return <svg {...common}><path d="M10 13a5 5 0 0 0 7.07 0l2.12-2.12a5 5 0 0 0-7.07-7.07L11 5" /><path d="M14 11a5 5 0 0 0-7.07 0L4.81 13.12a5 5 0 0 0 7.07 7.07L13 19" /></svg>
    case 'channels': return <svg {...common}><rect x="3" y="5" width="13" height="14" rx="3" /><path d="m16 10 5-3v10l-5-3" /><circle cx="9.5" cy="12" r="2" /></svg>
    case 'history': return <svg {...common}><circle cx="12" cy="12" r="9" /><path d="M12 7v5l3 2" /></svg>
    case 'settings': return <svg {...common}><circle cx="12" cy="12" r="3" /><path d="M19.4 15a1.7 1.7 0 0 0 .34 1.87l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.7 1.7 0 0 0-1.87-.34 1.7 1.7 0 0 0-1 1.56V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1-1.56 1.7 1.7 0 0 0-1.87.34l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.7 1.7 0 0 0 .34-1.87 1.7 1.7 0 0 0-1.56-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.56-1 1.7 1.7 0 0 0-.34-1.87l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.7 1.7 0 0 0 1.87.34H9a1.7 1.7 0 0 0 1-1.56V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.56 1.7 1.7 0 0 0 1.87-.34l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.7 1.7 0 0 0-.34 1.87V9a1.7 1.7 0 0 0 1.56 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1Z" /></svg>
    case 'sun': return <svg {...common}><circle cx="12" cy="12" r="4" /><path d="M12 2v2m0 16v2M4.9 4.9l1.4 1.4m11.4 11.4 1.4 1.4M2 12h2m16 0h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" /></svg>
    case 'moon': return <svg {...common}><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8Z" /></svg>
    case 'close': return <svg {...common}><path d="M18 6 6 18M6 6l12 12" /></svg>
    case 'power': return <svg {...common}><path d="M12 3v9" /><path d="M6.6 6.6a8 8 0 1 0 10.8 0" /></svg>
    case 'play': return <svg {...common}><path d="m8 5 11 7-11 7V5Z" /></svg>
    case 'stop': return <svg {...common}><rect x="6" y="6" width="12" height="12" rx="2" /></svg>
    case 'external': return <svg {...common}><path d="M14 4h6v6M20 4l-9 9" /><path d="M19 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1h5" /></svg>
    case 'folder': return <svg {...common}><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Z" /></svg>
    case 'film': return <svg {...common}><rect x="3" y="4" width="18" height="16" rx="2" /><path d="M7 4v16M17 4v16M3 9h4M3 15h4M17 9h4M17 15h4" /></svg>
    case 'text': return <svg {...common}><path d="M4 6h16M4 12h12M4 18h8" /><path d="M18 14v6m-3-3h6" /></svg>
    case 'trash': return <svg {...common}><path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3" /></svg>
    case 'search': return <svg {...common}><circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" /></svg>
    case 'box': return <svg {...common}><path d="M21 8.6 12 3 3 8.6v6.8L12 21l9-5.6V8.6Z" /><path d="m3 8.6 9 5.4 9-5.4" /><path d="M12 14v7" /></svg>
    case 'sparkle': return <svg {...common}><path d="M12 3v4M12 17v4M3 12h4M17 12h4" /><path d="m6 6 2.5 2.5M15.5 15.5 18 18M18 6l-2.5 2.5M8.5 15.5 6 18" /><circle cx="12" cy="12" r="2.2" /></svg>
    default: return <svg {...common}><circle cx="12" cy="12" r="9" /></svg>
  }
}

const PAGES: Page[] = ['download', 'caption', 'channels', 'library', 'vtranslate', 'workbench', 'monitor', 'scripts']
const initialPage = (): Page => {
  const h = window.location.hash.replace('#', '')
  if (h.startsWith('workbench/')) return 'workbench'
  return PAGES.includes(h as Page) ? (h as Page) : 'download'
}

const CLEAR_COPY: Record<ClearScope, { title: string; desc: string }> = {
  all: { title: '清空全部下载记录', desc: '将清除所有平台的下载记录与队列项。已保存的文件默认保留。' },
  link: { title: '清空链接下载记录', desc: '仅清除链接下载来源的记录与队列项，不影响视频号下载记录。' },
  wx: { title: '清空视频号下载记录', desc: '仅清除视频号下载任务与对应记录，不影响浏览记录与链接下载。' },
  caption: { title: '清空文案记录', desc: '将清除文案提取记录。勾选后可同时删除已落盘的文案文件。' },
  library: { title: '清空素材库记录', desc: '将清除视频下载记录、视频号浏览记录与文案索引。已保存的文件默认保留。' },
  vtranslate: { title: '清空视频翻译任务', desc: '将清除本地视频翻译任务记录。勾选后可同时删除已导出的 SRT / TXT 与硬字幕成片。' },
  fjkit: { title: '清空剪辑工作台任务', desc: '将清除混剪、调整、字幕、转换、音频、审片等任务记录。勾选后可同时删除工作台生成的成片与报告。' },
}

function ClearModal({ scope, busy, onCancel, onConfirm }: {
  scope: ClearScope; busy: boolean; onCancel: () => void; onConfirm: (deleteFiles: boolean) => void
}) {
  const [del, setDel] = useState(false)
  const copy = CLEAR_COPY[scope]
  return (
    <div className="modal-mask" onClick={onCancel}>
      <div className="modal" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
        <div className="modal-head"><h3>{copy.title}</h3></div>
        <div className="modal-body">
          <p>{copy.desc}</p>
          <label className="check-row">
            <input type="checkbox" checked={del} onChange={(e) => setDel(e.target.checked)} />
            <span>同时删除本地文件<span className="check-warn">（不可恢复，仅删除应用下载/文案目录内的文件）</span></span>
          </label>
        </div>
        <div className="modal-foot">
          <button className="btn btn-ghost btn-sm" onClick={onCancel}>取消</button>
          <button className={`btn btn-sm ${del ? 'btn-danger' : ''}`} disabled={busy} onClick={() => onConfirm(del)}>
            {busy ? '处理中…' : del ? '清空并删除文件' : '仅清空记录'}
          </button>
        </div>
      </div>
    </div>
  )
}

export default function App() {
  const [page, setPage] = useState<Page>(initialPage)
  const [theme, setTheme] = useState<Theme>(() => (localStorage.getItem('shiying.theme') === 'dark' ? 'dark' : 'light'))
  const [globalPlat, setGlobalPlat] = useState<string>(() => {
    const saved = localStorage.getItem('shiying.platform') || '全部'
    return saved === '全部' || (PLATFORM_ORDER as readonly string[]).includes(saved) ? saved : '全部'
  })
  const [monAcct, setMonAcct] = useState('')
  const [url, setUrl] = useState('')
  const [parsing, setParsing] = useState(false)
  const [parsed, setParsed] = useState<Parsed | null>(null)
  const [selected, setSelected] = useState<number>(0)
  const [error, setError] = useState('')
  const [toast, setToast] = useState('')
  const [tasks, setTasks] = useState<Task[]>([])
  const [history, setHistory] = useState<HistoryItem[]>([])
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [settings, setSettings] = useState<Settings>({ dir: '', cookieBrowser: 'auto' })
  const [dirDraft, setDirDraft] = useState('')
  const [health, setHealth] = useState<{ ok: boolean; wx: boolean; ff?: boolean; v?: string }>({ ok: false, wx: false })
  const [wx, setWx] = useState<{ running: boolean; consoleUrl: string; logTail: string; hint?: string }>({ running: false, consoleUrl: 'http://127.0.0.1:2025/console', logTail: '' })
  const [wxBusy, setWxBusy] = useState(false)
  const [capUrl, setCapUrl] = useState('')
  const [capModel, setCapModel] = useState('funasr')
  const [asrState, setAsrState] = useState<{ installed: boolean; runtimeReady: boolean; totalMB: number } | null>(null)
  const [capBusy, setCapBusy] = useState(false)
  const [captions, setCaptions] = useState<CaptionJob[]>([])
  const [xhsCookieDraft, setXhsCookieDraft] = useState('')
  const [xhsCookieSaved, setXhsCookieSaved] = useState('')
  const [kuaCookieDraft, setKuaCookieDraft] = useState('')
  const [kuaCookieSaved, setKuaCookieSaved] = useState('')
  const [prog, setProg] = useState(0)
  const [stage, setStage] = useState('')
  const [cookieBusy, setCookieBusy] = useState(false)
  const [comps, setComps] = useState<ComponentsState | null>(null)
  const [wxTasks, setWxTasks] = useState<Task[]>([])
  const [wxRecords, setWxRecords] = useState<WxRecord[]>([])
  const [wxDirDraft, setWxDirDraft] = useState('')
  const [wxDirBusy, setWxDirBusy] = useState(false)
  const [wxMsg, setWxMsg] = useState('')
  const [clearScope, setClearScope] = useState<ClearScope | null>(null)
  const [clearBusy, setClearBusy] = useState(false)
  const [libState, setLibState] = useState<LibraryState | null>(null)
  const [libChecked, setLibChecked] = useState<string[]>([])
  const [taskChecked, setTaskChecked] = useState<string[]>([])
  const [capChecked, setCapChecked] = useState<string[]>([])
  const [capExpanded, setCapExpanded] = useState<string[]>([])
  const [capExportFormat, setCapExportFormat] = useState<'csv' | 'txt'>('csv')
  const [fjChecked, setFjChecked] = useState<string[]>([])
  const [vtChecked, setVtChecked] = useState<string[]>([])
  const [vtTaskChecked, setVtTaskChecked] = useState<string[]>([])
  const [wxRecChecked, setWxRecChecked] = useState<string[]>([])
  const [wxTaskChecked, setWxTaskChecked] = useState<string[]>([])
  const [libQ, setLibQ] = useState('')
  const [libKind, setLibKind] = useState<'全部' | '视频'>('全部')
  const [libBusy, setLibBusy] = useState(false)
  const [notes, setNotes] = useState<Record<string, string>>({})
  const [scriptText, setScriptText] = useState('')
  const [scriptBusy, setScriptBusy] = useState(false)
  const [scriptMsg, setScriptMsg] = useState('')
  const [capBatchOpen, setCapBatchOpen] = useState(false)
  const [batchDlOpen, setBatchDlOpen] = useState(false)
  const [batchDlText, setBatchDlText] = useState('')
  const [batchDlBusy, setBatchDlBusy] = useState(false)
  const [batchDlMsg, setBatchDlMsg] = useState('')
  const [vtState, setVtState] = useState<VTranslateState | null>(null)
  const [vtFile, setVtFile] = useState<{ name: string; path: string; size: number } | null>(null)
  const [vtSource, setVtSource] = useState('auto')
  const [vtTarget, setVtTarget] = useState('auto')
  const [vtModel, setVtModel] = useState('base')
  const [vtBilingual, setVtBilingual] = useState(false)
  const [vtEngine, setVtEngine] = useState('auto')
  const [vtOutput, setVtOutput] = useState('all')
  const [vtVad, setVtVad] = useState(true)
  const [vtMaxChars, setVtMaxChars] = useState(26)
  const [vtFontSize, setVtFontSize] = useState(0)
  const [vtAvoidBurned, setVtAvoidBurned] = useState(true)
  const [vtSources, setVtSources] = useState<VtSourceFile[]>([])
  const [vtPath, setVtPath] = useState('')
  const [vtGlossary, setVtGlossary] = useState<Record<string, string>>({})
  const [vtLlm, setVtLlm] = useState({ baseUrl: '', apiKey: '', model: 'deepseek-chat' })
  const [vtProofIn, setVtProofIn] = useState('')
  const [vtProofOut, setVtProofOut] = useState('')
  const [vtProofBusy, setVtProofBusy] = useState(false)
  const [vtEditTask, setVtEditTask] = useState<string | null>(null)
  const [vtCues, setVtCues] = useState<Cue[]>([])
  const [vtCueBusy, setVtCueBusy] = useState(false)
  const [vtBusy, setVtBusy] = useState(false)
  const [vtUploading, setVtUploading] = useState(false)
  const [vtMsg, setVtMsg] = useState('')
  const [fjState, setFjState] = useState<FjState | null>(null)
  const [fjModule, setFjModule] = useState('montage')
  const [fjFiles, setFjFiles] = useState<string[]>([])
  const [fjUploading, setFjUploading] = useState(false)
  const [fjParams, setFjParams] = useState<Record<string, string | number | boolean>>({})
  const [fjBusy, setFjBusy] = useState(false)
  const [fjMsg, setFjMsg] = useState('')
  const [fjExportDir, setFjExportDir] = useState('')
  const [fjAnalyze, setFjAnalyze] = useState<{ count: number; files: { name: string; duration: number; orientation: string; shots: number; badSpans: number[][] }[] } | null>(null)
  const [fjAnalyzing, setFjAnalyzing] = useState(false)
  const [monState, setMonState] = useState<MonitorState | null>(null)
  const [monBusy, setMonBusy] = useState(false)
  const [monDecon, setMonDecon] = useState<MonitorDeconstruct | null>(null)
  const [monOpp, setMonOpp] = useState<MonitorOpportunity | null>(null)
  const [monAnalyzing, setMonAnalyzing] = useState(false)
  const [monDeconText, setMonDeconText] = useState('')
  const [monProgress, setMonProgress] = useState<{ running: boolean; phase: string; current: number; total: number; found: number; added: number; percent: number; account: string; detail: string } | null>(null)
  const monProgressTimer = useRef<number | null>(null)
  const [monLimit, setMonLimit] = useState(60)
  const [monName, setMonName] = useState('')
  const [monPlatform] = useState('douyin')
  const [monUrl, setMonUrl] = useState('')
  const [monInterval, setMonInterval] = useState(60)
  const [monChecked, setMonChecked] = useState<string[]>([])
  const [scState, setScState] = useState<ScriptsState | null>(null)
  const [scCategory, setScCategory] = useState('全部')
  const [scKeyword, setScKeyword] = useState('')
  const [scChecked, setScChecked] = useState<string[]>([])
  const [scCollapsed, setScCollapsed] = useState<string[]>([])
  const [scDraft, setScDraft] = useState('')
  const [scDraftEdit, setScDraftEdit] = useState(false)
  const [scBusy, setScBusy] = useState(false)
  const [scNewText, setScNewText] = useState('')
  const [scNewCategory, setScNewCategory] = useState('')
  const [scOpt, setScOpt] = useState({
    framework: 'auto', persona: 'first', tone: 'natural', targetSec: '0',
    creativity: '2', industry: '', audience: '', keepCta: true,
  })
  const [scAnalysis, setScAnalysis] = useState<{ keywords: string[]; roleCounts: Record<string, number>; estimatedSeconds: number } | null>(null)
  const compDownloadingRef = useRef(false)
  const inputRef = useRef<HTMLInputElement>(null)
  const wxDirRef = useRef('')

  useEffect(() => {
    document.documentElement.dataset.theme = theme
    localStorage.setItem('shiying.theme', theme)
  }, [theme])

  useEffect(() => {
    localStorage.setItem('shiying.platform', globalPlat)
  }, [globalPlat])

  // 切换平台时清空各页勾选，避免跨平台误删、误导出
  const chooseGlobalPlat = useCallback((p: string) => {
    setGlobalPlat(p)
    setTaskChecked([])
    setCapChecked([])
    setLibChecked([])
    setMonChecked([])
    setScChecked([])
    setWxTaskChecked([])
    setWxRecChecked([])
  }, [])

  useEffect(() => {
    if (!toast) return
    const t = setTimeout(() => setToast(''), 6000)
    return () => clearTimeout(t)
  }, [toast])

  useEffect(() => { wxDirRef.current = wxDirDraft }, [wxDirDraft])

  useEffect(() => {
    const syncHash = () => {
      setPage(initialPage())
      const m = window.location.hash.match(/^#workbench\/(\w+)$/)
      if (m && ['montage', 'filter', 'subtitle', 'convert', 'miyin', 'review'].includes(m[1])) {
        setFjModule(m[1])
      }
    }
    syncHash()
    window.addEventListener('hashchange', syncHash)
    return () => window.removeEventListener('hashchange', syncHash)
  }, [])

  const navigate = useCallback((p: Page) => {
    setPage(p)
    window.location.hash = p
    window.scrollTo({ top: 0, behavior: 'smooth' })
  }, [])

  const refresh = useCallback(async () => {
    const [t, h, s, st, he, cp, wt, wr, wd, asr] = await Promise.all([
      api.tasks().catch(() => null),
      api.history().catch(() => null),
      api.settings().catch(() => null),
      api.wxStatus().catch(() => null),
      api.health().catch(() => null),
      api.captions().catch(() => null),
      api.wxTasks().catch(() => null),
      api.wxRecords().catch(() => null),
      api.wxDir().catch(() => null),
      api.asrStatus().catch(() => null),
    ])
    if (t) setTasks(t.tasks || [])
    if (h) setHistory(h || [])
    if (s) { setSettings(s); setDirDraft(s.dir) }
    if (wd?.wxDir) setWxDirDraft(wd.wxDir)
    if (st) setWx({ running: st.running, consoleUrl: st.consoleUrl, logTail: st.logTail || '', hint: st.hint || '' })
    if (cp) setCaptions(cp.jobs || [])
    if (wt) setWxTasks(wt.tasks || [])
    if (wr) setWxRecords(wr.records || [])
    if (asr) setAsrState({ installed: asr.installed, runtimeReady: asr.runtimeReady, totalMB: asr.totalMB })
    if (he) setHealth({ ok: he.ok, wx: he.wx, ff: (he as unknown as { ff?: boolean }).ff, v: (he as unknown as { version?: string }).version })
    else setHealth({ ok: false, wx: false })
    if (!he || !s) setError('本机内核连接异常，请确认服务正在运行或重启应用。')
  }, [])

  useEffect(() => {
    refresh()
    const timer = setInterval(() => {
      api.tasks().then((r) => setTasks(r.tasks || [])).catch(() => {})
      api.captions().then((r) => setCaptions(r.jobs || [])).catch(() => {})
      api.wxTasks().then((r) => setWxTasks(r.tasks || [])).catch(() => {})
      api.wxRecords().then((r) => setWxRecords(r.records || [])).catch(() => {})
      api.wxStatus().then((r) => setWx({ running: r.running, consoleUrl: r.consoleUrl, logTail: r.logTail || '', hint: r.hint || '' })).catch(() => {})
      api.health().then((he) => setHealth({ ok: he.ok, wx: he.wx, ff: (he as unknown as { ff?: boolean }).ff, v: (he as unknown as { version?: string }).version })).catch(() => {})
    }, 1200)
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'l') {
        e.preventDefault()
        navigate('download')
        setTimeout(() => inputRef.current?.focus(), 60)
      }
      if (e.key === 'Escape') setSettingsOpen(false)
    }
    // 视频号控制台的下载动作交由主应用配对校验 + 本地解密通道
    const onMsg = (e: MessageEvent) => {
      const d = e.data
      if (!d || d.type !== 'SHIYING_WX_DOWNLOAD' || !Array.isArray(d.videos)) return
      setWxMsg(`已接收 ${d.videos.length} 项，正在校验链接与密钥…`)
      Promise.all(d.videos.map((v: { id: string; title?: string; cover?: string }) =>
        api.wxDownload({ id: v.id, title: v.title, cover: v.cover, out_dir: wxDirRef.current }).catch(() => null)
      )).then(() => {
        api.wxTasks().then((r) => setWxTasks(r.tasks || [])).catch(() => {})
        setWxMsg('已提交到拾影下载队列，进度与保存位置见下方')
      })
    }
    window.addEventListener('keydown', onKey)
    window.addEventListener('message', onMsg)
    return () => {
      clearInterval(timer)
      window.removeEventListener('keydown', onKey)
      window.removeEventListener('message', onMsg)
    }
  }, [refresh, navigate])

  const wxDownloadRecord = async (r: WxRecord) => {
    setWxMsg(`正在校验「${r.title.slice(0, 18)}…」的链接与密钥…`)
    try {
      await api.wxDownload({ id: r.id, title: r.title, cover: r.cover, out_dir: wxDirDraft })
      const t = await api.wxTasks()
      setWxTasks(t.tasks || [])
      setWxMsg('已加入下载队列，配对有效时自动开始下载')
    } catch (e) {
      setWxMsg((e as Error).message || '下载启动失败')
    }
  }

  const wxCaptionRecord = async (r: WxRecord) => {
    setWxMsg(`已提交「${r.title.slice(0, 18)}…」提取口播文案（按视频 ID / 封面核对）`)
    try {
      const expect = { id: r.id, title: r.title, cover: r.cover, duration: r.duration, size: r.size }
      const job = await api.caption(`wx://${r.id}`, capModel, expect)
      setCaptions((prev) => [{ ...job, title: r.title, platform: 'weixin' }, ...prev.filter((x) => x.id !== job.id)])
      navigate('caption')
    } catch (e) {
      setWxMsg((e as Error).message || '文案提取启动失败')
    }
  }

  const wxSyncPairs = async () => {
    try {
      const r = await api.wxPairsSync()
      const rec = await api.wxRecords()
      setWxRecords(rec.records || [])
      setWxMsg(`已同步 ${r.total} 组链接密钥；在微信中重新播放新视频后点此刷新可获取最新配对`)
    } catch (e) {
      setWxMsg((e as Error).message || '同步失败')
    }
  }

  const saveWxDir = async (dir?: string) => {
    const target = (dir ?? wxDirDraft).trim()
    if (!target) { setWxMsg('请先填写或选择视频号保存目录。'); return }
    setWxDirBusy(true)
    try {
      const r = await api.saveWxDir(target)
      setWxDirDraft(r.wxDir)
      setWxMsg(`视频号保存目录已设为：${r.wxDir}`)
    } catch (e) {
      setWxMsg((e as Error).message || '保存目录失败')
    } finally {
      setWxDirBusy(false)
    }
  }

  const pickWxDir = async () => {
    setWxDirBusy(true)
    try {
      const r = await api.pickWxDir(wxDirDraft)
      if (r.error) { setWxMsg(`目录选择器异常：${r.error}；可直接在输入框粘贴路径后按回车保存`); return }
      if (r.cancelled) { setWxMsg('已取消选择目录'); return }
      if (r.wxDir) {
        setWxDirDraft(r.wxDir)
        setWxMsg(`视频号保存目录已设为：${r.wxDir}`)
      }
    } catch (e) {
      setWxMsg((e as Error).message || '打开目录选择器失败，可直接在输入框粘贴路径后按回车保存')
    } finally {
      setWxDirBusy(false)
    }
  }

  const refreshWxAll = async () => {
    const [rec, wt] = await Promise.all([api.wxRecords().catch(() => null), api.wxTasks().catch(() => null)])
    if (rec) setWxRecords(rec.records || [])
    if (wt) setWxTasks(wt.tasks || [])
    await refresh()
    setToast('视频号记录与任务已刷新')
  }

  const fail = (msg: string) => { setError(msg); setToast(msg) }

  const doParse = async (value?: string) => {
    const target = (value ?? url).trim()
    if (!target) { fail('请先粘贴视频链接。'); return }
    setUrl(target)
    setParsing(true)
    setError('')
    setParsed(null)
    try {
      const r = await api.parse(target)
      setParsed(r)
      setSelected(0)
      if (!r.formats?.length) fail('已获取视频信息，但未解析到可用画质。')
      else setToast(`解析成功，共 ${r.formats.length} 个可用画质`)
    } catch (e) {
      fail((e as Error).message || '解析失败')
    } finally {
      setParsing(false)
    }
  }

  const pasteInto = async (auto = false) => {
    try {
      // 纯本地 Win32 剪贴板读取，不触发浏览器权限弹窗
      let text = ''
      try {
        const r = await api.clipboardRead()
        text = r.text || ''
      } catch {
        text = await navigator.clipboard.readText().catch(() => '')
      }
      const t = (text || '').trim()
      if (!t) {
        if (!auto) fail('剪贴板是空的，请先复制分享文案或链接。')
        return
      }
      setUrl(t)
      if (!auto) { setToast('已粘贴剪贴板内容，开始解析'); doParse(t) }
    } catch {
      if (!auto) fail('请点输入框后按 Ctrl+V 手动粘贴。')
    }
  }

  // 解析进度：阶段文案 + 渐进百分比（解析为单次请求，按耗时推进展示）
  useEffect(() => {
    if (!parsing) { setProg(0); return }
    const t0 = Date.now()
    const id = setInterval(() => {
      const s = (Date.now() - t0) / 1000
      const p = Math.min(96, Math.round((1 - Math.exp(-s / 5)) * 100))
      setProg(p)
      setStage(s < 1.5 ? '正在提交链接…' : s < 4 ? '正在展开分享链接…' : s < 9 ? '正在提取视频元数据…' : '正在核对可用画质…')
    }, 150)
    return () => clearInterval(id)
  }, [parsing])

  // 打开即预填剪贴板内容，粘贴即可解析
  useEffect(() => { pasteInto(true) }, [])

  const startDownload = async () => {
    if (!parsed) return
    const fmt: Format | undefined = parsed.formats[selected]
    if (!fmt) return
    setError('')
    try {
      await api.download({
        url: parsed.webpageUrl || url,
        title: parsed.title,
        formatId: fmt.id,
        directUrl: fmt.directUrl || '',
        label: fmt.label,
        kind: parsed.kind,
        images: parsed.images,
        cover: parsed.cover,
        platform: parsed.platform,
      })
      const t = await api.tasks()
      setTasks(t.tasks || [])
      setToast('已加入下载队列，开始下载')
    } catch (e) {
      fail((e as Error).message || '启动下载失败')
    }
  }

  const runBatchDownload = async () => {
    const lines = (batchDlText || '').split(/\r?\n/).map((s) => s.trim()).filter(Boolean)
    if (!lines.length) { fail('请至少粘贴一条视频链接或分享文案'); return }
    setBatchDlBusy(true); setError('')
    let ok = 0
    const errs: string[] = []
    for (let i = 0; i < lines.length; i++) {
      setBatchDlMsg(`正在解析并加入队列 ${i + 1} / ${lines.length}…`)
      try {
        const r = await api.parse(lines[i])
        const idx = dedupeFormatIndices(r.formats || [])[0] ?? 0
        const f = r.formats[idx]
        if (!f) throw new Error('未解析到可用画质')
        await api.download({
          url: r.webpageUrl || lines[i], title: r.title, formatId: f.id,
          directUrl: f.directUrl || '', label: f.label, kind: r.kind,
          images: r.images, cover: r.cover, platform: r.platform,
        })
        ok++
      } catch (e) {
        errs.push(`第 ${i + 1} 条：${(e as Error).message || '解析失败'}`)
      }
    }
    try { setTasks((await api.tasks()).tasks || []) } catch {}
    const msg = `已加入 ${ok} / ${lines.length} 个下载任务${errs.length ? `，${errs.length} 条失败` : ''}`
    setBatchDlMsg(msg)
    setToast(msg)
    if (errs.length) setError(errs.slice(0, 3).join('；'))
    setBatchDlBusy(false)
  }

  const openPath = async (p: string, folder = false) => {
    try {
      const r = await api.open(p, folder) as { ok?: boolean; error?: string }
      if (r && r.ok === false) {
        const msg = r.error || '打开失败，请检查文件是否仍存在。'
        setError(msg); setToast(msg)
        return
      }
      setToast(folder ? '已打开所在文件夹' : '已打开文件')
    } catch (e) {
      const msg = (e as Error).message || '打开文件夹失败，请手动复制目录到资源管理器。'
      setError(msg); setToast(msg)
    }
  }

  const toggleCheck = (list: string[], id: string, set: (v: string[]) => void) => {
    set(list.includes(id) ? list.filter((x) => x !== id) : [...list, id])
  }

  const deleteSelected = async (scope: 'library' | 'task' | 'fjkit' | 'caption' | 'vtranslate' | 'wxtask', ids: string[], label: string, deleteFiles = false) => {
    if (!ids.length) { setToast(`请先勾选要删除的${label}`); return }
    if (deleteFiles && !confirm(`将删除勾选的 ${ids.length} 项${label}及其本地文件？此操作不可恢复。`)) return
    try {
      const r = await api.itemsDelete(scope, ids, deleteFiles)
      const setters: Record<typeof scope, (v: string[]) => void> = {
        library: setLibChecked, task: setTaskChecked, fjkit: setFjChecked, caption: setCapChecked,
        vtranslate: setVtTaskChecked, wxtask: setWxTaskChecked,
      }
      setters[scope]([])
      await refresh()
      if (scope === 'library') await loadLibrary()
      if (scope === 'vtranslate') setVtState(await api.vtStatus())
      setToast(`已删除 ${r.removed || ids.length} 项${label}${deleteFiles ? `，清理 ${r.deleted || 0} 个本地文件` : '（本地文件已保留）'}`)
    } catch (e) {
      const msg = (e as Error).message || '删除选中项失败'
      setError(msg); setToast(msg)
    }
  }

  const doClear = async (deleteFiles: boolean) => {
    if (!clearScope) return
    setClearBusy(true)
    setError('')
    try {
      let removed = 0
      let deleted = 0
      if (clearScope === 'caption') {
        const r = await api.clearCaptions(deleteFiles)
        removed = r.removed || 0
        deleted = r.deleted || 0
      } else if (clearScope === 'link') {
        const r = await api.clearHistory('link', deleteFiles)
        await api.clearTasks(deleteFiles)
        removed = r.removed || 0
        deleted = r.deleted || 0
      } else if (clearScope === 'wx') {
        const r = await api.clearHistory('wx', deleteFiles)
        await api.clearWxTasks(deleteFiles)
        removed = r.removed || 0
        deleted = r.deleted || 0
      } else if (clearScope === 'library') {
        const r = await api.clearHistory('library', deleteFiles)
        await api.clearTasks(deleteFiles)
        await api.clearWxTasks(deleteFiles)
        removed = r.removed || 0
        deleted = r.deleted || 0
      } else if (clearScope === 'vtranslate') {
        removed = vtState?.tasks.length || 0
        await api.vtClear(deleteFiles)
        const s = await api.vtStatus()
        setVtState(s)
        setVtFile(null)
        setVtPath('')
      } else if (clearScope === 'fjkit') {
        removed = fjState?.tasks.length || 0
        await api.fjClear(deleteFiles)
        setFjState(await api.fjStatus())
        setFjFiles([])
      } else {
        const r = await api.clearHistory('all', deleteFiles)
        await api.clearTasks(deleteFiles)
        await api.clearWxTasks(deleteFiles)
        removed = r.removed || 0
        deleted = r.deleted || 0
      }
      setClearScope(null)
      await refresh()
      setToast(`已清空 ${removed} 条记录${deleteFiles ? `，删除 ${deleted} 个本地文件` : '（本地文件已保留）'}`)
    } catch (e) {
      fail((e as Error).message || '清空失败')
    } finally {
      setClearBusy(false)
    }
  }

  const clearBrowse = async () => {
    setError('')
    try {
      const r = await api.clearWxRecords()
      await refresh()
      setToast(r.note || `已清除 ${r.removed} 条视频号浏览记录与 ${r.pairsCleared} 组配对`)
    } catch (e) {
      fail((e as Error).message || '清除浏览记录失败')
    }
  }

  const pickDefaultDir = async () => {
    try {
      const r = await api.pickDir(dirDraft || settings.dir)
      if (r.error) { setToast(`目录选择器异常：${r.error}`); return }
      if (r.cancelled) { setToast('已取消选择目录'); return }
      if (r.dir) { setDirDraft(r.dir); setToast(`已选择保存目录：${r.dir}`) }
    } catch (e) {
      fail((e as Error).message || '打开目录选择器失败，可直接在输入框粘贴路径后保存')
    }
  }

  const pickLibraryDir = async () => {
    try {
      const r = await api.pickDir(settings.dir)
      if (r.error) { fail(`目录选择器异常：${r.error}`); return }
      if (r.cancelled) { setToast('已取消选择目录'); return }
      if (r.dir) {
        await api.saveSettings({ dir: r.dir, cookieBrowser: settings.cookieBrowser })
        setDirDraft(r.dir)
        await refresh()
        setToast(`素材保存目录已设为：${r.dir}`)
      }
    } catch (e) {
      fail((e as Error).message || '打开目录选择器失败，可直接在偏好设置中粘贴路径')
    }
  }

  const loadLibrary = useCallback(async () => {
    setLibBusy(true)
    try {
      const [r, n] = await Promise.all([api.library(), api.scriptNotes().catch(() => ({}))])
      setLibState(r)
      setNotes(n)
      if (r.pruned) await refresh()  // 后端已清理失效下载记录，同步左侧角标
    } catch (e) {
      setError((e as Error).message || '素材库加载失败')
    } finally {
      setLibBusy(false)
    }
  }, [refresh])

  useEffect(() => {
    if (page === 'library') loadLibrary()
    if (page === 'caption') api.scriptNotes().then(setNotes).catch(() => {})
    if (page === 'vtranslate') {
      api.vtStatus().then(setVtState).catch(() => {})
      api.vtSources().then((r) => setVtSources(r.files || [])).catch(() => {})
      api.vtGlossary().then((r) => setVtGlossary(r.items || {})).catch(() => {})
      api.vtLlm().then((r) => setVtLlm((p) => ({ ...p, baseUrl: r.baseUrl || '', apiKey: r.apiKey || '', model: r.model || p.model }))).catch(() => {})
    }
    if (page === 'workbench') api.fjStatus().then(setFjState).catch(() => {})
  }, [page, loadLibrary])


  // 视频翻译 / 剪辑工作台任务自动刷新
  useEffect(() => {
    if (page !== 'vtranslate' && page !== 'workbench') return
    const t = setInterval(() => {
      if (page === 'vtranslate') api.vtStatus().then(setVtState).catch(() => {})
      if (page === 'workbench') api.fjStatus().then(setFjState).catch(() => {})
    }, 1500)
    return () => clearInterval(t)
  }, [page])

  const runBatchScripts = async () => {
    const lines = scriptText.split(/\r?\n/).map((s) => s.trim()).filter(Boolean)
    if (!lines.length) { setScriptMsg('请先每行粘贴一条分享链接。'); setToast('请先每行粘贴一条分享链接'); return }
    setScriptBusy(true)
    setScriptMsg(`正在提交 ${lines.length} 条链接…`)
    let ok = 0
    for (const line of lines) {
      try { await api.caption(line, capModel); ok++ } catch {}
    }
    setScriptText('')
    const r = await api.captions()
    setCaptions(r.jobs || [])
    setScriptMsg(`已提交 ${ok}/${lines.length} 条到口播拆解表，转写进度会自动刷新`)
    setToast(`已提交 ${ok}/${lines.length} 条到口播拆解表`)
  }

  const exportCaptions = (rows: CaptionJob[], format: 'csv' | 'txt' = capExportFormat) => {
    if (!rows.length) { setToast('请先勾选或选择要导出的文案'); return }
    const esc = (s: string) => `"${String(s || '').replace(/"/g, '""').replace(/\r?\n/g, ' ')}"`
    let content: string
    if (format === 'csv') {
      const head = ['平台', '标题', '作者', '状态', '口播文案', '拆解备注']
      content = [head.join(',')].concat(rows.map((c) =>
        [platformLabel(c.platform), c.title, c.author, c.status, c.text, notes[c.id] || ''].map(esc).join(','))).join('\r\n')
    } else {
      content = rows.map((c, i) => [
        `===== ${i + 1}. ${c.title || c.url} =====`,
        `平台：${platformLabel(c.platform)}${c.author ? ` · 作者：${c.author}` : ''}`,
        `状态：${c.status === 'completed' ? '已完成' : c.status === 'running' ? '提取中' : '失败'}`,
        '--- 口播文案 ---',
        c.text || c.error || '（无内容）',
        notes[c.id] ? `--- 拆解备注 ---\n${notes[c.id]}` : '',
      ].filter(Boolean).join('\n')).join('\n\n')
    }
    const blob = new Blob(['\uFEFF' + content], { type: format === 'csv' ? 'text/csv;charset=utf-8' : 'text/plain;charset=utf-8' })
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    const stamp = new Date().toISOString().slice(0, 10)
    a.download = rows.length === 1
      ? `拾影集流_${(rows[0].title || '文案').replace(/[\\/:*?"<>|]/g, '_').slice(0, 36)}.${format}`
      : `拾影集流_口播拆解表_${stamp}.${format}`
    a.click()
    URL.revokeObjectURL(a.href)
    setToast(`已导出 ${rows.length} 条文案（${format.toUpperCase()}）`)
  }

  const saveSettings = async () => {
    try {
      await api.saveSettings({ dir: dirDraft.trim(), cookieBrowser: settings.cookieBrowser })
      await refresh()
      setSettingsOpen(false)
      setToast('偏好设置已保存')
    } catch (e) {
      fail((e as Error).message || '保存设置失败')
    }
  }

  const quitApp = async () => {
    try {
      await api.shutdown()
      setToast('拾影·集流 已退出，本地服务已停止')
    } catch (e) {
      setError((e as Error).message || '退出失败')
    }
  }

  const loadManualCookie = useCallback(async () => {
    try {
      const r = await api.manualCookieStatus()
      setXhsCookieSaved(r.cookies?.xhs?.updated || '')
      setKuaCookieSaved(r.cookies?.kuaishou?.updated || '')
    } catch { /* 忽略 */ }
  }, [])

  useEffect(() => {
    if (settingsOpen) loadManualCookie()
  }, [settingsOpen, loadManualCookie])

  const saveCookie = async (plat: 'xhs' | 'kuaishou') => {
    setCookieBusy(true)
    try {
      await api.saveManualCookie(plat, plat === 'xhs' ? xhsCookieDraft : kuaCookieDraft)
      await loadManualCookie()
      if (plat === 'xhs') setXhsCookieDraft(''); else setKuaCookieDraft('')
      setToast(`${plat === 'xhs' ? '小红书' : '快手'} Cookie 已保存，解析与下载会自动使用`)
    } catch (e) {
      setToast((e as Error).message || '保存失败')
    } finally {
      setCookieBusy(false)
    }
  }

  const toggleWx = async () => {
    setWxBusy(true)
    setError('')
    try {
      const r = wx.running ? await api.wxStop() : await api.wxStart()
      setWx((old) => ({ ...old, running: r.running }))
      setToast(r.running ? '视频号本地引擎已启动' : '视频号本地引擎已停止')
    } catch (e) {
      fail((e as Error).message || '视频号引擎操作失败')
    } finally {
      setWxBusy(false)
    }
  }

  const startCaption = async () => {
    const target = capUrl.trim()
    if (!target) { fail('请先粘贴视频链接或分享文案。'); return }
    setCapBusy(true)
    setError('')
    try {
      await api.caption(target, capModel)
      setCapUrl('')
      const r = await api.captions()
      setCaptions(r.jobs || [])
      setToast('已提交文案提取任务')
    } catch (e) {
      fail((e as Error).message || '文案提取启动失败')
    } finally {
      setCapBusy(false)
    }
  }

  const loadComps = useCallback(async () => {
    try {
      const r = await api.components()
      const items = r.components || []
      setComps({ compDir: r.compDir, components: items })
      const downloading = items.some((c) => c.job?.status === 'downloading')
      if (compDownloadingRef.current && !downloading) setToast('组件安装完成，可直接返回使用')
      compDownloadingRef.current = downloading
    } catch { /* 组件中心不可用时不阻塞主流程 */ }
  }, [])

  const loadMonitor = useCallback(async () => {
    try { setMonState(await api.monitorStatus()) } catch { /* 忽略单次轮询失败 */ }
  }, [])
  const loadScripts = useCallback(async () => {
    try { setScState(await api.scriptsStatus(scCategory, scKeyword)) } catch { /* 忽略单次失败 */ }
  }, [scCategory, scKeyword])

  useEffect(() => { loadComps(); loadMonitor(); loadScripts() }, [loadComps, loadMonitor, loadScripts])
  useEffect(() => {
    if (page === 'monitor' || page === 'scripts') {
      const t = setInterval(() => { if (page === 'monitor') loadMonitor(); else loadScripts() }, 4000)
      return () => clearInterval(t)
    }
  }, [page, loadMonitor, loadScripts])
  useEffect(() => {
    const active = comps?.components.some((c) => c.job?.status === 'downloading')
    if (!active) return
    const t = setInterval(loadComps, 1200)
    return () => clearInterval(t)
  }, [comps, loadComps])

  const compInstalled = (id: string) => comps?.components.find((c) => c.id === id)?.installed ?? true

  const vtPickMulti = async (list: File[]) => {
    if (!list.length) return
    setVtUploading(true)
    setVtMsg(`正在上传 0 / ${list.length}…`)
    const parts: { name: string; path: string; size: number }[] = []
    try {
      const r = await api.fjUpload(list, (done, total, name) => {
        setVtMsg(`正在上传 ${done} / ${total}：${name}`)
      })
      parts.push(...(r.files || []))
      const paths = parts.map((f) => f.path)
      if (paths.length) {
        setVtSources((prev) => [...parts.map((f) => ({ name: f.name, path: f.path, size: f.size, at: Date.now() })),
          ...(prev || []).filter((x) => !paths.includes(x.path))])
        setVtChecked((prev) => Array.from(new Set([...prev, ...paths])))
        if (parts.length === 1) { setVtPath(parts[0].path); setVtFile(null) }
        setVtMsg(`已添加 ${parts.length} 个本地视频`)
        setToast(`已添加 ${parts.length} 个本地视频`)
      } else {
        setVtMsg('')
        setToast('未收到上传文件')
      }
    } catch (e) {
      if (parts.length) {
        const paths = parts.map((f) => f.path)
        setVtSources((prev) => [...parts.map((f) => ({ name: f.name, path: f.path, size: f.size, at: Date.now() })),
          ...(prev || []).filter((x) => !paths.includes(x.path))])
        setVtChecked((prev) => Array.from(new Set([...prev, ...paths])))
      }
      fail((e as Error).message || '视频载入失败')
    } finally {
      setVtUploading(false)
    }
  }

  const vtStart = async () => {
    const files = Array.from(new Set([
      ...vtChecked,
      ...(vtPath ? [vtPath] : []),
      ...(vtFile?.path ? [vtFile.path] : []),
    ]))
    if (!files.length) { setVtMsg('请先勾选素材，或上传本地视频'); setToast('请先选择要翻译的视频'); return }
    setVtBusy(true)
    setVtMsg('')
    try {
      let ok = 0
      for (const fp of files) {
        try {
          await api.vtStart({
            file: fp, source: vtSource, target: vtTarget,
            model: vtModel, format: 'srt', bilingual: vtBilingual,
            engine: vtEngine, output: vtOutput, vadFilter: vtVad, maxChars: vtMaxChars,
            fontSize: vtFontSize, avoidBurned: vtAvoidBurned,
          })
          ok++
        } catch (e) { fail((e as Error).message || `启动失败：${fp}`) }
      }
      setVtState(await api.vtStatus())
      setVtMsg(ok ? `已启动 ${ok} 项：原音轨提取 → 术语纠错/VAD过滤 → 逐句翻译 → 译文硬字幕成片 + SRT/TXT` : '')
      if (ok) setToast(`已启动 ${ok} 个视频翻译任务`)
    } catch (e) {
      fail((e as Error).message || '启动翻译失败')
    } finally {
      setVtBusy(false)
    }
  }

  const vtSaveReview = async (reburn: boolean) => {
    if (!vtEditTask) return
    setVtCueBusy(true)
    try {
      await api.vtSaveCues(vtEditTask, vtCues, reburn)
      setToast(reburn ? '已保存并重新烧录成片' : '已保存字幕核对表')
      setVtEditTask(null)
      setVtState(await api.vtStatus())
    } catch (e) {
      fail((e as Error).message || '保存核对表失败')
    } finally {
      setVtCueBusy(false)
    }
  }

  const vtSaveLlmCfg = async () => {
    try {
      await api.vtSaveLlm(vtLlm)
      setVtState(await api.vtStatus())
      setToast('精译与纠错接口已保存')
    } catch (e) { fail((e as Error).message || '保存失败') }
  }

  const vtProofText = async () => {
    if (!vtProofIn.trim()) { fail('请输入待纠错文字'); return }
    setVtProofBusy(true)
    try {
      const r = await api.vtProofread({ text: vtProofIn })
      setVtProofOut(r.text || '')
      setToast('AI 文字纠错完成')
    } catch (e) { fail((e as Error).message || '文字纠错失败') }
    finally { setVtProofBusy(false) }
  }

  const vtProofCues = async () => {
    if (!vtCues.length) { setToast('当前没有可纠错的原文'); return }
    setVtCueBusy(true)
    try {
      const r = await api.vtProofread({ cues: vtCues })
      if (r.cues?.length) setVtCues(r.cues)
      setToast('已逐句 AI 纠错原文，请核对后保存')
    } catch (e) { fail((e as Error).message || '逐句纠错失败') }
    finally { setVtCueBusy(false) }
  }

  const vtSaveGlossary = async () => {
    try {
      await api.vtSaveGlossary(vtGlossary)
      setVtState(await api.vtStatus())
      setToast('品牌术语表已保存')
    } catch (e) { fail((e as Error).message || '保存失败') }
  }

  const fjRun = async () => {
    if (!fjFiles.length) {
      setFjMsg('请先选择素材文件'); setToast('请先选择素材文件'); return
    }
    setFjBusy(true)
    setFjMsg('')
    try {
      await api.fjStart(fjModule, { files: fjFiles, ...(fjExportDir ? { exportDir: fjExportDir } : {}), ...fjParams })
      setFjState(await api.fjStatus())
      setFjMsg('任务已提交，正在后台处理')
      setToast('剪辑任务已提交，正在后台处理')
    } catch (e) {
      fail((e as Error).message || '启动失败')
    } finally {
      setFjBusy(false)
    }
  }

  const fjLoadLibrary = async () => {
    try {
      const r = await api.vtSources()
      setVtSources(r.files || [])
      setToast(`已载入 ${r.files?.length || 0} 个本地视频`)
    } catch (e) { fail((e as Error).message || '载入失败') }
  }

  const fjPickDir = async (kind: 'material' | 'export') => {
    try {
      const r = await api.pickDir(kind === 'export' ? fjExportDir : '')
      if (r.error) { fail(`目录选择器异常：${r.error}`); return }
      if (r.cancelled || !r.dir) return
      if (kind === 'export') {
        setFjExportDir(r.dir)
        setToast(`导出目录：${r.dir}`)
        return
      }
      const s = await api.fjScanDir(r.dir)
      if (!s.ok) { fail(s.error || '扫描目录失败'); return }
      const paths = (s.files || []).map((f) => f.path)
      if (!paths.length) { setToast('该目录没有可用音视频素材'); return }
      setVtSources((prev) => [...(s.files || []).map((f) => ({ name: f.name, path: f.path, size: f.size, at: Date.now() })),
        ...(prev || []).filter((x) => !paths.includes(x.path))])
      setFjFiles((prev) => Array.from(new Set([...prev, ...paths])))
      setToast(`已从素材目录导入 ${paths.length} 个文件`)
    } catch (e) { fail((e as Error).message || '选择目录失败') }
  }

  const fjRunAnalyze = async () => {
    if (!fjFiles.length) { setToast('请先勾选素材再分析镜头'); return }
    setFjAnalyzing(true)
    try {
      const r = await api.fjAnalyze({
        files: fjFiles,
        analyzeRatio: Number(fjParams.analyzeRatio || 0.6),
        skipBad: !!fjParams.skipBad,
      })
      setFjAnalyze(r)
      setToast(`镜头分析完成：可合成 ${r.count} 段`)
    } catch (e) { fail((e as Error).message || '镜头分析失败') }
    finally { setFjAnalyzing(false) }
  }

  const monAdd = async () => {
    if (!monUrl.trim()) { setToast('请填写对标账号主页链接'); return }
    setMonBusy(true)
    try {
      const r = await api.monitorAdd({ name: monName.trim(), platform: monPlatform, url: monUrl.trim(), intervalMin: monInterval })
      setMonUrl(''); setMonName('')
      await loadMonitor()
      setToast(r.account.name ? `已添加「${r.account.name}」，正在同步账号与近期作品…` : '已添加，首次采集后将自动用作者昵称作账号备注…')
      await monCollect(r.account.id)
    } catch (e) { fail((e as Error).message || '添加账号失败') }
    finally { setMonBusy(false) }
  }

  const monPollProgress = () => {
    if (monProgressTimer.current) window.clearInterval(monProgressTimer.current)
    const tick = async () => {
      try {
        const p = await api.monitorProgress()
        setMonProgress(p)
        if (!p.running && monProgressTimer.current) {
          window.clearInterval(monProgressTimer.current)
          monProgressTimer.current = null
        }
      } catch { /* 忽略单次进度轮询失败 */ }
    }
    tick()
    monProgressTimer.current = window.setInterval(tick, 700)
  }

  const monDeconstruct = async () => {
    if (monAnalyzing) return
    const text = monDeconText.trim()
    if (!monChecked.length && !text && !(monState?.items || []).length) {
      setToast('请先采集作品，或粘贴一段文案再拆解'); return
    }
    setMonAnalyzing(true)
    try {
      const r = await api.monitorDeconstruct({ keys: monChecked, text, limit: 20 })
      setMonDecon(r)
      setToast(`已完成 ${r.count} 条内容拆解`)
    } catch (e) { fail((e as Error).message || '内容拆解失败') }
    finally { setMonAnalyzing(false) }
  }

  const monFindOpportunity = async () => {
    if (monAnalyzing) return
    const text = monDeconText.trim()
    if (!monChecked.length && !text && !(monState?.items || []).length) {
      setToast('请先采集作品，或粘贴一段文案再找机会'); return
    }
    setMonAnalyzing(true)
    try {
      const r = await api.monitorOpportunity({ keys: monChecked, text, limit: 20 })
      setMonOpp(r)
      setToast(`已生成 ${r.angles.length} 个可迁移选题角度`)
    } catch (e) { fail((e as Error).message || '生成机会清单失败') }
    finally { setMonAnalyzing(false) }
  }

  const exportDraftWord = async () => {
    if (!scDraft.trim()) { fail('请先生成或输入二创稿'); return }
    try {
      const r = await api.scriptsExportDraft(scDraft)
      setToast(`Word 已导出（${r.blocks} 个段落）并打开`)
      openPath(r.file)
    } catch (e) { fail((e as Error).message || '导出 Word 失败') }
  }

  const monCollect = async (id = '') => {
    setMonBusy(true)
    monPollProgress()
    try {
      const r = await api.monitorCollect(id, monLimit)
      await loadMonitor()
      await api.monitorProgress().then(setMonProgress).catch(() => {})
      setToast(r.added ? `增量采集完成：新增 ${r.added} 条作品` : '采集完成，暂无新作品')
      for (const d of r.details || []) if (d.error) fail(`${d.name || d.id}：${d.error}`)
      for (const d of r.details || []) if (d.warning) setToast(d.warning)
    } catch (e) { fail((e as Error).message || '采集失败') }
    finally {
      if (monProgressTimer.current) { window.clearInterval(monProgressTimer.current); monProgressTimer.current = null }
      setMonBusy(false)
    }
  }

  const scAddFromText = async (text: string, title = '', source = '', platform = '') => {
    try {
      const r = await api.scriptsAdd({ text, title, source, platform })
      await loadScripts()
      setToast(r.duplicate ? '该文案已在文案整理库中' : '已加入文案整理，并自动归类')
    } catch (e) { fail((e as Error).message || '加入文案整理失败') }
  }

  // 提取单条作品口播文案并归档（不含 busy 状态管理，供单条与批量复用）
  const monCaptionCore = async (item: { key: string; url: string; title: string; platform: string }) => {
    const job = await api.caption(item.url, 'funasr')
    let text = ''
    for (let i = 0; i < 90; i++) {
      const r = await api.captions()
      const cur = (r.jobs || []).find((j) => j.id === job.id)
      if (cur?.status === 'completed') { text = String(cur.text || '').trim(); break }
      if (cur?.status === 'failed') { throw new Error(cur.error || '文案提取失败') }
      await new Promise((res) => setTimeout(res, 1000))
    }
    if (!text) throw new Error('文案提取超时，已提交后台处理，完成后可在「文案提取」页查看')
    await api.monitorItemCaption(item.key, text)
    await scAddFromText(text, item.title, item.url, item.platform)
    return text
  }

  const activeCount = useMemo(() => tasks.filter((t) => t.status === 'running').length, [tasks])
  const wxRunning = useMemo(() => wxTasks.filter((t) => t.status === 'running'), [wxTasks])
  const libKinds = useMemo(() => {
    const items = (libState?.items || []).filter((x) => globalPlat === '全部' || platformLabel(x.platform) === globalPlat)
    const count = (k: '全部' | '视频') => k === '全部' ? items.length : items.filter((x) => x.kind === k).length
    const size = (k: '全部' | '视频') => items.filter((x) => k === '全部' || x.kind === k).reduce((a, b) => a + (b.size || 0), 0)
    return {
      '全部': { count: count('全部'), size: size('全部') },
      '视频': { count: count('视频'), size: size('视频') },
    }
  }, [libState, globalPlat])
  const libPlatformSummary = useMemo(() => {
    const map = new Map<string, { count: number; size: number }>()
    for (const it of libState?.items || []) {
      const k = platformLabel(it.platform)
      const cur = map.get(k) || { count: 0, size: 0 }
      cur.count += 1
      cur.size += it.size || 0
      map.set(k, cur)
    }
    return map
  }, [libState])

  // 全局平台维度：平台筛选只保留在素材库（下拉），其他列表不再按平台过滤
  const matchPlat = useCallback((raw?: string) => globalPlat === '全部' || platformLabel(raw) === globalPlat, [globalPlat])
  const visibleTasks = tasks
  const visibleCaptions = captions
  const visibleWxTasks = wxTasks
  const visibleMonItems = useMemo(() => (monState?.items || []).filter((x) => !monAcct || x.accountName === monAcct), [monState, monAcct])
  const visibleScriptItems = scState?.items || []
  const fjMediaKind = fjFiles.some((f) => /\.pdf$/i.test(f)) ? 'pdf'
    : fjFiles.some((f) => /\.(jpe?g|png|webp|bmp|gif|ico|tiff?)$/i.test(f)) ? 'image' : 'video'

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark"><Icon name="film" size={20} /></div>
          <div className="brand-title"><strong>拾影 · 集流</strong><small>SHIYING STUDIO</small></div>
        </div>
        <nav className="side-nav" aria-label="主导航">
          <div className="side-group">
            <div className="nav-label">工作台</div>
            <button className="side-item" data-active={page === 'download'} onClick={() => navigate('download')}><Icon name="link" size={17} />链接下载</button>
            <button className="side-item" data-active={page === 'caption'} onClick={() => navigate('caption')}><Icon name="text" size={17} />文案提取 · 转文字</button>
            <button className="side-item" data-active={page === 'channels'} onClick={() => navigate('channels')}><Icon name="channels" size={17} />视频号下载</button>
            <button className="side-item" data-active={page === 'vtranslate'} onClick={() => navigate('vtranslate')}><Icon name="text" size={17} />视频翻译</button>
            <button className="side-item" data-active={page === 'workbench'} onClick={() => navigate('workbench')}><Icon name="film" size={17} />剪辑工作台</button>
            <button className="side-item" data-active={page === 'monitor'} onClick={() => navigate('monitor')}><Icon name="search" size={17} />对标账号订阅</button>
          </div>
          <div className="side-group">
            <div className="nav-label">资料</div>
            <button className="side-item" data-active={page === 'scripts'} onClick={() => navigate('scripts')}><Icon name="text" size={17} />文案整理{(scState?.total || 0) > 0 && <span className="side-count">{scState?.total}</span>}</button>
            <button className="side-item" data-active={page === 'library'} onClick={() => navigate('library')}>
              <Icon name="box" size={17} />素材库{!!libState?.items.length && <span className="side-count">{libState.items.length}</span>}
            </button>
          </div>
          <div className="side-group">
            <div className="nav-label">系统</div>
            <button className="side-item" onClick={() => setSettingsOpen(true)}><Icon name="settings" size={17} />偏好设置</button>
          </div>
        </nav>
        <div className="side-foot">
          <div className="status-pill" data-off={!health.ok || health.ff === false} title="本机引擎状态">
            <i />{!health.ok ? '连接中' : health.ff === false ? '引擎异常' : '内核就绪'}
          </div>
          <button className="side-item" onClick={() => setTheme(theme === 'light' ? 'dark' : 'light')}>
            <Icon name={theme === 'light' ? 'moon' : 'sun'} size={17} />{theme === 'light' ? '深色模式' : '浅色模式'}
          </button>
        </div>
      </aside>

      <div className="content">
        <main className="main">
          {error && (
            <div className="notice" role="alert">
              <span className="notice-text">{error}</span>
              <button className="link-btn" onClick={() => setError('')}>关闭</button>
            </div>
          )}
          {toast && (
            <div className="notice notice-ok" role="status">
              <span className="notice-text">{toast}</span>
              <button className="link-btn" onClick={() => setToast('')}>关闭</button>
            </div>
          )}

        {page === 'download' && (
          <>
            <section className="hero hero-compact">
              <h1>链接粘贴，视频到手</h1>
              <p className="hero-sub">抖音、小红书、B站、快手与更多站点，整段分享文案直接粘贴，自动识别链接。</p>
              <div className="url-bar">
                <input
                  ref={inputRef}
                  className="url-input"
                  value={url}
                  onChange={(e) => setUrl(e.target.value)}
                  onKeyDown={(e) => { if (e.key === 'Enter') doParse() }}
                  placeholder="粘贴分享文案或视频链接，自动识别并解析…"
                  spellCheck={false}
                />
                <button className="btn btn-ghost" onClick={() => pasteInto(false)}><Icon name="text" size={15} />粘贴</button>
                <button className="btn" disabled={parsing} onClick={() => doParse()}>
                  <Icon name="link" size={16} />{parsing ? '解析中…' : '解析'}
                </button>
              </div>
              <div className="cap-action-bar" style={{ marginTop: 10 }}>
                <button className={`btn btn-sm ${batchDlOpen ? '' : 'btn-ghost'}`} onClick={() => setBatchDlOpen((v) => !v)}>
                  <Icon name="link" size={14} />批量下载
                </button>
                <small className="batch-msg" style={{ margin: 0 }}>每行一条链接 / 分享文案，支持多平台同时解析并下载</small>
              </div>
              {batchDlOpen && (
                <div className="batch-input" style={{ marginTop: 10 }}>
                  <textarea rows={4} value={batchDlText} onChange={(e) => setBatchDlText(e.target.value)}
                    placeholder={'每行粘贴一条，支持抖音 / 小红书 / B站 / 快手等多平台：\nhttps://www.bilibili.com/video/BVxxxx\nhttps://v.douyin.com/xxxx/'}
                    spellCheck={false} />
                  <div className="batch-ops">
                    <button className="btn" disabled={batchDlBusy} onClick={runBatchDownload}>
                      <Icon name="sparkle" size={15} />{batchDlBusy ? '批量处理中…' : '批量解析并下载'}
                    </button>
                    <button className="btn btn-ghost btn-sm" onClick={() => { setBatchDlText(''); setBatchDlMsg('') }}>清空</button>
                    {batchDlMsg && <small className="batch-msg">{batchDlMsg}</small>}
                  </div>
                </div>
              )}
            </section>

            <div className="grid">
              <section className="card">
                <div className="card-head"><h2>解析结果</h2><span>{parsed ? `${dedupeFormatIndices(parsed.formats).length} 个画质` : '等待链接'}</span></div>
                <div className="card-body">
                  {!parsed ? (
                    <div className="empty">
                      <Icon name="film" size={38} />
                      <strong>粘贴分享文案开始解析</strong>
                      <small>自动提取抖音口令、小红书/ B站分享文案中的链接，也可直接粘贴纯网址</small>
                    </div>
                  ) : (
                    <>
                      <div className="result-top">
                        {parsed.cover ? <img className="cover" src={parsed.cover} alt="" referrerPolicy="no-referrer" /> : <div className="cover-ph"><Icon name="film" size={24} /></div>}
                        <div className="result-meta">
                          <div className="badges">
                            <span className="badge">{platformLabel(parsed.platform || '网页视频')}</span>
                            {parsed.kind && <span className="badge" data-tone="accent">{parsed.kind}</span>}
                            {parsed.duration > 0 && <span className="badge" data-tone="neutral">{formatDuration(parsed.duration)}</span>}
                            {parsed.formats[selected]?.source && <span className="badge" data-tone="neutral">{parsed.formats[selected].source}</span>}
                          </div>
                          <h3 className="result-title">{parsed.title}</h3>
                          <div className="result-sub">{parsed.author ? `作者：${parsed.author}` : '本机解析 · 无第三方中转'}</div>
                        </div>
                      </div>
                      <p className="section-label">选择画质</p>
                      <div className="format-list">
                        {dedupeFormatIndices(parsed.formats).map((i) => {
                          const f = parsed.formats[i]
                          return (
                            <button className="format-row" key={`${f.id}_${i}`} data-selected={i === selected} onClick={() => setSelected(i)}>
                              <span className="format-radio" />
                              <span className="format-label">{f.label}</span>
                              <span className="format-detail">{f.ext.toUpperCase()}{f.size ? ` · ${formatSize(f.size)}` : ''}{f.directUrl ? ' · 直链' : ''}</span>
                            </button>
                          )
                        })}
                      </div>
                      <div className="result-actions">
                        <button className="btn" onClick={startDownload}><Icon name="play" size={16} />加入下载队列</button>
                        <button className="btn btn-ghost" onClick={() => { setParsed(null); setUrl(''); setError('') }}>清空</button>
                      </div>
                    </>
                  )}
                </div>
              </section>

              <section className="card">
                <div className="card-head">
                  <h2>下载队列</h2>
                  <div className="head-dir">
                    <Icon name="folder" size={14} />
                    <span className="head-dir-path" title={settings.dir}>{settings.dir || '保存目录未设置'}</span>
                    <button className="link-btn" onClick={() => openPath(settings.dir, true)}>打开文件夹</button>
                  </div>
                  <div className="head-ops">
                    <span>{activeCount ? `${activeCount} 个进行中` : `${visibleTasks.length} 个任务`}</span>
                    <button className="btn btn-ghost btn-sm" disabled={!tasks.length && !history.some((h) => h.platform !== '视频号')}
                      onClick={() => setClearScope('link')}><Icon name="trash" size={14} />清空记录</button>
                  </div>
                </div>
                <div className="card-body">
                  {!!visibleTasks.length && (
                    <div className="batch-bar">
                      <input type="checkbox" aria-label="全选任务"
                        checked={visibleTasks.length > 0 && visibleTasks.every((t) => taskChecked.includes(t.id))}
                        onChange={(e) => setTaskChecked(e.target.checked ? visibleTasks.map((t) => t.id) : [])} />
                      <strong>已选 {taskChecked.filter((id) => visibleTasks.some((t) => t.id === id)).length} 项</strong>
                      <button className="btn btn-ghost btn-sm" disabled={!taskChecked.length}
                        onClick={() => deleteSelected('task', taskChecked.filter((id) => visibleTasks.some((t) => t.id === id)), '下载任务')}>删除选中</button>
                      <button className="link-btn" onClick={() => setTaskChecked([])}>取消选择</button>
                    </div>
                  )}
                  {!visibleTasks.length ? (
                    <div className="empty">
                      <Icon name="link" size={38} />
                      <strong>{globalPlat === '全部' ? '暂无链接下载任务' : `「${globalPlat}」暂无下载任务`}</strong>
                      <small>{globalPlat === '全部' ? '解析后点击「加入下载队列」；视频号下载请前往「视频号」页查看' : '可在上方平台栏切换「全部」查看其他平台'}</small>
                    </div>
                  ) : (
                    <div className="task-list">
                      {visibleTasks.slice(0, 20).map((t) => (
                        <div className="task" key={t.id} data-status={t.status} data-checked={taskChecked.includes(t.id)}>
                          <input type="checkbox" aria-label="勾选任务" style={{ alignSelf: 'center' }}
                            checked={taskChecked.includes(t.id)} onChange={() => toggleCheck(taskChecked, t.id, setTaskChecked)} />
                          <CoverImg src={t.cover || (t.status === 'completed' && t.file ? `/api/thumb?file=${encodeURIComponent(t.file)}` : '')} className="task-thumb" phClass="task-thumb-ph" iconSize={17} />
                          <div className="task-main">
                            <div className="task-head">
                              <span className="hist-plat">{platformLabel(t.platform || '视频号')}</span>
                              <span className="task-title" title={t.title}>{t.title}</span>
                              <span className="task-state" data-status={t.status}>
                                {t.status === 'running' ? '下载中' : t.status === 'completed' ? '已完成' : t.status === 'cancelled' ? '已取消' : '失败'}
                              </span>
                            </div>
                            <div className="bar"><i style={{ width: `${Math.min(100, Math.max(0, t.percent || 0))}%` }} /></div>
                            <div className="task-meta">
                              <span>{t.label || '默认画质'}{t.speed ? ` · ${t.speed}` : ''}{t.percent ? ` · ${Math.round(t.percent)}%` : ''}</span>
                              {t.status === 'running' && !t.id.startsWith('wx') && <button className="link-btn" onClick={async () => { try { await api.cancel(t.id); setToast('已取消该下载任务') } catch (e) { fail((e as Error).message || '取消失败') } }}>取消</button>}
                              {t.status === 'completed' && t.file && <>
                                <button className="link-btn" onClick={() => openPath(t.file)}>打开文件</button>
                                <button className="link-btn" onClick={() => openPath(t.file, true)}>所在文件夹</button>
                              </>}
                            </div>
                            {t.error && <div className="task-err">{t.error}</div>}
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </section>
            </div>
          </>
        )}

        {page === 'caption' && (
          <>
            <section className="hero">
              <div className="hero-copy">
                <div className="eyebrow">CAPTURE · 文案归集</div>
                <h1>一链入文，口播尽取</h1>
                <p className="hero-sub">粘贴抖音 / 小红书 / B站 / 快手分享链接，本地转写口播文案，繁体自动转简体；支持批量链接提取。</p>
              </div>
              <div className="url-bar">
                <input
                  className="url-input"
                  value={capUrl}
                  onChange={(e) => setCapUrl(e.target.value)}
                  onKeyDown={(e) => { if (e.key === 'Enter') startCaption() }}
                  placeholder="粘贴分享文案或链接，自动提取文案…"
                  spellCheck={false}
                />
                <select className="model-select" value={capModel} onChange={(e) => setCapModel(e.target.value)} title="本地转写引擎">
                  <option value="funasr">FunASR 精准中文</option>
                </select>
                <button className="btn" disabled={capBusy} onClick={startCaption}>
                  <Icon name="text" size={16} />{capBusy ? '提交中…' : '提取'}
                </button>
              </div>
              <div className="cap-action-bar">
                <button className={`btn btn-sm ${capBatchOpen ? '' : 'btn-ghost'}`} onClick={() => setCapBatchOpen((v) => !v)}>
                  <Icon name="link" size={14} />批量链接提取
                </button>
                <small className="batch-msg" style={{ margin: 0 }}>本地音视频提取请前往「剪辑工作台 → 字幕」</small>
              </div>
              {capBatchOpen && (
                <div className="batch-input" style={{ marginTop: 10 }}>
                  <textarea rows={3} value={scriptText} onChange={(e) => setScriptText(e.target.value)}
                    placeholder={'每行粘贴一条链接/分享文案，支持哔哩哔哩、抖音、小红书、视频号、快手等：\nhttps://v.douyin.com/xxxx/\nhttps://www.bilibili.com/video/BVxxxx'}
                    spellCheck={false} />
                  <div className="batch-ops">
                    <button className="btn" disabled={scriptBusy} onClick={runBatchScripts}>
                      <Icon name="sparkle" size={15} />{scriptBusy ? '提交中…' : '批量提取口播'}
                    </button>
                  </div>
                  {scriptMsg && <small className="batch-msg">{scriptMsg}</small>}
                </div>
              )}
              {asrState && !asrState.installed && (
                <div className="comp-path" style={{ marginTop: 14 }}>
                  FunASR / Paraformer 精准中文转写模型文件缺失（模型已随完整绿色版内置，约 {asrState.totalMB} MB）。请重新解压完整绿色版，或检查 <code>components/funasr</code> 目录是否被清理。
                </div>
              )}
            </section>
            <section className="card">
              <div className="card-head">
                <h2>文案记录</h2>
                <div className="head-ops">
                  <span>{visibleCaptions.length} 条</span>
                  <button className="btn btn-ghost btn-sm" disabled={!visibleCaptions.length}
                    onClick={() => setCapExpanded(visibleCaptions.map((c) => c.id))}>全部展开</button>
                  <button className="btn btn-ghost btn-sm" disabled={!capExpanded.length}
                    onClick={() => setCapExpanded([])}>全部收起</button>
                  <button className="btn btn-ghost btn-sm" disabled={!captions.length} onClick={() => setClearScope('caption')}>
                    <Icon name="trash" size={14} />清空记录
                  </button>
                </div>
              </div>
              <div className="card-body">
                {!!visibleCaptions.length && (
                  <div className="batch-bar">
                    <input type="checkbox" aria-label="全选文案记录"
                      checked={visibleCaptions.length > 0 && visibleCaptions.every((c) => capChecked.includes(c.id))}
                      onChange={(e) => setCapChecked(e.target.checked ? visibleCaptions.map((c) => c.id) : [])} />
                    <strong>已选 {capChecked.filter((id) => visibleCaptions.some((c) => c.id === id)).length} 项</strong>
                    <select className="model-select" style={{ width: 104, padding: '4px 8px' }}
                      value={capExportFormat} onChange={(e) => setCapExportFormat(e.target.value as 'csv' | 'txt')} title="导出格式">
                      <option value="csv">CSV 格式</option><option value="txt">TXT 格式</option>
                    </select>
                    <button className="btn btn-ghost btn-sm" disabled={!capChecked.length}
                      onClick={() => exportCaptions(visibleCaptions.filter((c) => capChecked.includes(c.id)))}>导出选中</button>
                    <button className="btn btn-ghost btn-sm" disabled={!capChecked.length}
                      onClick={() => deleteSelected('caption', capChecked.filter((id) => visibleCaptions.some((c) => c.id === id)), '文案记录')}>删除选中</button>
                    <button className="link-btn" onClick={() => setCapChecked([])}>取消选择</button>
                  </div>
                )}
                {!visibleCaptions.length ? (
                  <div className="empty">
                    <Icon name="text" size={38} />
                    <strong>{globalPlat === '全部' ? '粘贴链接开始提取' : `「${globalPlat}」暂无文案记录`}</strong>
                    <small>{globalPlat === '全部' ? '粘贴视频链接后本地转写口播文案，繁体自动转简体' : '可在上方平台栏切换「全部」查看其他平台'}</small>
                  </div>
                ) : (
                  <div className="task-list">
                    {visibleCaptions.map((c) => {
                      const open = capExpanded.includes(c.id)
                      return (
                        <div className="caption-item" key={c.id} data-status={c.status} data-checked={capChecked.includes(c.id)}>
                          <div className="task-head">
                            <input type="checkbox" aria-label="勾选文案记录" checked={capChecked.includes(c.id)}
                              onChange={() => toggleCheck(capChecked, c.id, setCapChecked)} />
                            {c.platform && <span className="hist-plat">{platformLabel(c.platform)}</span>}
                            <span className="task-title" title={c.title}>{c.title || c.url}</span>
                            <span className="task-state" data-status={c.status}>
                              {c.status === 'running' ? (c.step || '提取中') : c.status === 'completed' ? '已完成' : '失败'}
                            </span>
                            <button className="link-btn" onClick={() => toggleCheck(capExpanded, c.id, setCapExpanded)}>
                              {open ? '收起' : '展开'}
                            </button>
                            <button className="link-btn" onClick={() => deleteSelected('caption', [c.id], '文案记录')}>删除</button>
                          </div>
                          {c.status === 'running' && (
                            <div className="bar" style={{ margin: '9px 0 4px' }}>
                              <i style={{ width: `${Math.min(100, Math.max(3, c.progress || 3))}%` }} />
                            </div>
                          )}
                          {!open && c.text && <div className="caption-preview" title={c.text}>{c.text.split('\n').find((l) => l.trim()) || c.text}</div>}
                          {open && c.text && <pre className="caption-text">{c.text}</pre>}
                          {c.error && <div className="task-err">{c.error}</div>}
                          {open && c.status === 'completed' && (
                            <div className="task-meta">
                              <span>{platformLabel(c.platform)} · {c.kind}{c.model ? ` · ${c.model}` : ''}</span>
                              <button className="link-btn" onClick={() => { navigator.clipboard?.writeText(c.text).then(() => setToast('已复制口播文案'), () => setToast('复制失败，请手动选中文字复制')) }}>复制文案</button>
                              <button className="link-btn" onClick={() => exportCaptions([c])}>导出单条 {capExportFormat.toUpperCase()}</button>
                              {c.file && <button className="link-btn" onClick={() => openPath(c.file, true)}>打开文件夹</button>}
                            </div>
                          )}
                        </div>
                      )
                    })}
                  </div>
                )}
              </div>
            </section>
          </>
        )}

        {page === 'channels' && (
          <>
            {!compInstalled('wxengine') ? (
              <section className="card">
                <div className="card-body empty empty-tall">
                  <Icon name="channels" size={40} />
                  <strong>视频号引擎文件缺失</strong>
                  <small>视频号引擎已随完整绿色版内置。请重新解压完整绿色版，或检查 engine/wx_channel/wx_channel.exe 是否存在。</small>
                </div>
              </section>
            ) : (
              <>
                <section className="wx-banner">
              <div>
                <h2>微信视频号 · 素材归集</h2>
                <p>监听捕获 → 链接与密钥配对校验 → 本地解密下载 / 口播转写，全在本机完成。</p>
              </div>
              <div className="wx-actions">
                <span className="status-pill" data-off={!wx.running}><i />{wx.running ? '监听运行中' : '引擎未启动'}</span>
                <button className="btn btn-sm" disabled={wxBusy} onClick={toggleWx}>
                  <Icon name={wx.running ? 'stop' : 'play'} size={15} />{wxBusy ? '处理中…' : wx.running ? '停止监听' : '启动监听'}
                </button>
              </div>
              {wx.hint && <div className="wx-hint">{wx.hint}</div>}
              {wxMsg && <div className="wx-hint" data-tone="ok">{wxMsg}<button className="link-btn" style={{ marginLeft: 10 }} onClick={() => setWxMsg('')}>关闭</button></div>}
            </section>

            <section className="wx-dir-bar">
              <div className="wx-dir-main">
                <span className="wx-dir-label"><Icon name="folder" size={15} />视频号保存目录</span>
                <input
                  className="wx-dir-input"
                  value={wxDirDraft}
                  onChange={(e) => setWxDirDraft(e.target.value)}
                  onKeyDown={(e) => { if (e.key === 'Enter') saveWxDir() }}
                  placeholder="选择或粘贴视频号文件的保存目录，回车保存…"
                  spellCheck={false}
                />
              </div>
              <div className="wx-dir-ops">
                <button className="btn btn-ghost btn-sm" disabled={wxDirBusy} onClick={pickWxDir}>
                  <Icon name="folder" size={14} />选择目录
                </button>
                <button className="btn btn-ghost btn-sm" onClick={() => openPath(wxDirDraft, true)}><Icon name="external" size={14} />打开文件夹</button>
              </div>
            </section>

            <div className="wx-toolbar">
              <div className="wx-section-title">浏览记录<span>{wxRecords.length} 条</span></div>
              <div className="wx-toolbar-ops">
                <span>点击「下载原片」自动校验一次性密钥；密钥过期时请在微信重新播放后点「刷新配对」</span>
                <button className="btn btn-ghost btn-sm" onClick={refreshWxAll}><Icon name="history" size={14} />刷新记录</button>
                <button className="btn btn-ghost btn-sm" onClick={wxSyncPairs}><Icon name="sparkle" size={14} />刷新配对</button>
                <button className="btn btn-ghost btn-sm" disabled={!wxRecords.length} onClick={clearBrowse}><Icon name="trash" size={14} />清除浏览记录</button>
              </div>
            </div>

            <section className="card">
              <div className="card-body">
                {!!wxRecords.length && (
                  <div className="batch-bar">
                    <input type="checkbox" aria-label="全选浏览记录"
                      checked={wxRecords.every((r) => wxRecChecked.includes(r.id))}
                      onChange={(e) => setWxRecChecked(e.target.checked ? wxRecords.map((r) => r.id) : [])} />
                    <strong>已选 {wxRecChecked.filter((id) => wxRecords.some((r) => r.id === id)).length} 项</strong>
                    <button className="btn btn-ghost btn-sm" disabled={!wxRecChecked.length}
                      onClick={async () => {
                        const sel = wxRecords.filter((r) => wxRecChecked.includes(r.id))
                        for (const r of sel) await wxDownloadRecord(r)
                        setToast(`已提交 ${sel.length} 条视频号下载`)
                      }}>下载选中</button>
                    <button className="btn btn-ghost btn-sm" disabled={!wxRecChecked.length}
                      onClick={async () => {
                        const sel = wxRecords.filter((r) => wxRecChecked.includes(r.id))
                        for (const r of sel) await wxCaptionRecord(r)
                        setToast(`已提交 ${sel.length} 条文案提取`)
                      }}>提取选中文案</button>
                    <button className="link-btn" onClick={() => setWxRecChecked([])}>取消选择</button>
                    <button className="btn btn-danger btn-sm" disabled={!wxRecChecked.length}
                      onClick={async () => {
                        const ids = wxRecords.filter((r) => wxRecChecked.includes(r.id)).map((r) => r.id)
                        try {
                          const r = await api.deleteWxRecords(ids)
                          setWxRecChecked([])
                          await refreshWxAll()
                          setToast(r.note || `已清除 ${r.removed} 条浏览记录`)
                        } catch (e) { fail((e as Error).message || '清除选中记录失败') }
                      }}>清除选中记录</button>
                  </div>
                )}
                {!wxRecords.length ? (
                  <div className="empty">
                    <Icon name="channels" size={38} />
                    <strong>还没有监听到视频号记录</strong>
                    <small>启动监听后，在微信 PC 版打开视频号浏览任意视频，记录会自动出现在此处</small>
                  </div>
                ) : (
                  <div className="wx-rec-grid">
                    {wxRecords.map((r) => (
                      <div className="wx-rec-card" key={r.id} data-checked={wxRecChecked.includes(r.id)}>
                        <input type="checkbox" className="wx-rec-check" aria-label="勾选浏览记录" checked={wxRecChecked.includes(r.id)}
                          onChange={() => toggleCheck(wxRecChecked, r.id, setWxRecChecked)} />
                        <CoverImg src={r.cover} className="wx-rec-cover" phClass="wx-rec-cover wx-rec-cover-ph" iconSize={22} />
                        <div className="wx-rec-body">
                          <div className="wx-rec-title" title={r.title}>{r.title}</div>
                          <div className="wx-rec-sub">{r.author || '视频号'}{r.duration ? ` · ${formatDuration(Math.round(r.duration / 1000))}` : ''}{r.size ? ` · ${formatSize(r.size)}` : ''}{r.candidateCount ? ` · ${r.candidateCount} 组配对` : ''}</div>
                          <div className="wx-rec-ops">
                            <button className="btn btn-sm" onClick={() => wxDownloadRecord(r)}><Icon name="play" size={13} />下载原片</button>
                            <button className="btn btn-ghost btn-sm" onClick={() => wxCaptionRecord(r)}><Icon name="text" size={13} />提取文案</button>
                          </div>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </section>

            <section className="card wx-task-card">
              <div className="card-head">
                <h2>视频号下载任务</h2>
                <div className="head-dir">
                  <Icon name="folder" size={14} />
                  <span className="head-dir-path" title={wxDirDraft}>{wxDirDraft || '保存目录未设置'}</span>
                  <button className="link-btn" onClick={() => openPath(wxDirDraft, true)}>打开文件夹</button>
                </div>
                <div className="head-ops">
                  <span>{wxRunning.length ? `${wxRunning.length} 个进行中` : `${visibleWxTasks.length} 项`}</span>
                  <button className="btn btn-ghost btn-sm" disabled={!wxTasks.length && !history.some((h) => h.platform === '视频号')}
                    onClick={() => setClearScope('wx')}><Icon name="trash" size={14} />清空记录</button>
                </div>
              </div>
              <div className="card-body">
                {!!visibleWxTasks.length && (
                  <div className="batch-bar">
                    <input type="checkbox" aria-label="全选视频号任务"
                      checked={visibleWxTasks.every((t) => wxTaskChecked.includes(t.id))}
                      onChange={(e) => setWxTaskChecked(e.target.checked ? visibleWxTasks.map((t) => t.id) : [])} />
                    <strong>已选 {wxTaskChecked.filter((id) => visibleWxTasks.some((t) => t.id === id)).length} 项</strong>
                    <button className="btn btn-ghost btn-sm" disabled={!wxTaskChecked.length}
                      onClick={() => deleteSelected('wxtask', wxTaskChecked.filter((id) => visibleWxTasks.some((t) => t.id === id)), '视频号任务')}>删除选中</button>
                    <button className="btn btn-danger btn-sm" disabled={!wxTaskChecked.length}
                      onClick={() => deleteSelected('wxtask', wxTaskChecked.filter((id) => visibleWxTasks.some((t) => t.id === id)), '视频号任务及文件', true)}>删除选中及文件</button>
                    <button className="link-btn" onClick={() => setWxTaskChecked([])}>取消选择</button>
                  </div>
                )}
                {!visibleWxTasks.length ? (
                  <div className="empty">
                    <Icon name="film" size={34} />
                    <strong>暂无视频号下载任务</strong>
                    <small>从上方浏览记录点击「下载原片」，进度与保存位置会实时显示在这里</small>
                  </div>
                ) : (
                  <div className="task-list">
                    {visibleWxTasks.map((t) => {
                      const dest = t.file || t.dir || wxDirDraft
                      return (
                        <div className="task" key={t.id} data-status={t.status} data-checked={wxTaskChecked.includes(t.id)}>
                          <input type="checkbox" aria-label="勾选视频号任务" style={{ alignSelf: 'center' }}
                            checked={wxTaskChecked.includes(t.id)} onChange={() => toggleCheck(wxTaskChecked, t.id, setWxTaskChecked)} />
                          <CoverImg src={t.cover || (t.status === 'completed' && t.file ? `/api/thumb?file=${encodeURIComponent(t.file)}` : '')} className="task-thumb" phClass="task-thumb-ph" iconSize={17} />
                          <div className="task-main">
                            <div className="task-head">
                              <span className="hist-plat">{platformLabel(t.platform || '视频号')}</span>
                              <span className="task-title" title={t.title}>{t.title}</span>
                              <span className="task-state" data-status={t.status}>
                                {t.status === 'running' ? (t.step || '下载中') : t.status === 'completed' ? '已完成' : '失败'}
                              </span>
                            </div>
                            <div className="bar"><i style={{ width: `${Math.min(100, Math.max(0, t.percent || 0))}%` }} /></div>
                            <div className="task-meta">
                              <span>{t.speed ? `${t.speed} · ` : ''}{Math.round(t.percent || 0)}%</span>
                            </div>
                            <div className="task-path">
                              <Icon name="folder" size={13} />
                              <span className="task-path-text" title={dest}>{dest}</span>
                              {t.file && <button className="link-btn" onClick={() => openPath(t.file)}>打开文件</button>}
                              <button className="link-btn" onClick={() => openPath(t.file || dest, true)}>打开文件夹</button>
                            </div>
                            {t.error && <div className="task-err">{t.error}</div>}
                          </div>
                        </div>
                      )
                    })}
                  </div>
                )}
              </div>
            </section>
              </>
            )}
          </>
        )}

        {page === 'library' && (() => {
          const q = libQ.trim().toLowerCase()
          const rows = (libState?.items || []).filter((it) => {
            if (libKind !== '全部' && it.kind !== libKind) return false
            if (!matchPlat(it.platform)) return false
            if (!q) return true
            return [it.kind, it.platform, it.author, it.date, it.title, it.workId, it.standardName, it.file]
              .some((v) => String(v || '').toLowerCase().includes(q))
          })
          return (
            <>
              <section className="hero hero-compact">
                <h1>素材库</h1>
                <p className="hero-sub">下载记录与素材归集一处；支持抖音、小红书、视频号、快手、哔哩哔哩等平台，全部保存在本机。</p>
                <div className="url-bar">
                  <input className="url-input" value={libQ} onChange={(e) => setLibQ(e.target.value)}
                    placeholder="搜索分类、平台、日期、标题或文件名…" spellCheck={false} />
                  <select className="model-select" value={globalPlat} onChange={(e) => chooseGlobalPlat(e.target.value)}>
                    <option value="全部">全部平台</option>
                    {PLATFORM_ORDER.map((p) => <option key={p} value={p}>{p}</option>)}
                  </select>
                  <button className="btn btn-ghost" onClick={pickLibraryDir}><Icon name="settings" size={14} />选择目录</button>
                  <button className="btn btn-ghost" onClick={() => openPath(settings.dir, true)}><Icon name="folder" size={14} />保存目录</button>
                  <button className="btn" disabled={libBusy} onClick={loadLibrary}>{libBusy ? '加载中…' : '刷新'}</button>
                </div>
              </section>
              <div className="hist-stats">
                {(['全部'] as const).map((k) => (
                  <button key={k} className="hist-stat" data-active={libKind === k} onClick={() => setLibKind(k)}>
                    <strong>全部素材</strong>
                    <span>{libKinds[k].count} 项</span>
                    {libKinds[k].size > 0 && <small>{formatSize(libKinds[k].size)}</small>}
                  </button>
                ))}
                {Array.from(libPlatformSummary.entries()).slice(0, 8).map(([k, st]) => (
                  <button key={k} className="hist-stat" data-active={globalPlat === k} onClick={() => chooseGlobalPlat(globalPlat === k ? '全部' : k)}>
                    <strong>{k}</strong>
                    <span>{st.count} 项</span>
                    {st.size > 0 && <small>{formatSize(st.size)}</small>}
                  </button>
                ))}
              </div>
              <section className="card">
                <div className="card-head">
                  <h2>{libKind === '全部' ? '全部素材与下载记录' : `${libKind}素材与下载记录`}</h2>
                  <div className="head-ops">
                    <span>{rows.length} 项 · {formatSize(rows.reduce((a, b) => a + (b.size || 0), 0))}</span>
                    <button className="btn btn-ghost btn-sm" disabled={!libState?.items?.length} onClick={() => setClearScope('library')}>
                      <Icon name="trash" size={14} />清空记录
                    </button>
                  </div>
                </div>
                <div className="card-body">
                  {!!rows.length && (
                    <div className="batch-bar">
                      <input type="checkbox" aria-label="全选素材"
                        checked={!!rows.length && rows.every((it) => libChecked.includes(it.id))}
                        onChange={(e) => setLibChecked(e.target.checked ? rows.map((it) => it.id) : [])} />
                      <strong>已选 {libChecked.filter((id) => rows.some((it) => it.id === id)).length} 项</strong>
                      <button className="btn btn-ghost btn-sm" disabled={!libChecked.length}
                        onClick={() => deleteSelected('library', libChecked.filter((id) => rows.some((it) => it.id === id)), '素材')}>删除选中记录</button>
                      <button className="btn btn-danger btn-sm" disabled={!libChecked.length}
                        onClick={() => deleteSelected('library', libChecked.filter((id) => rows.some((it) => it.id === id)), '素材及文件', true)}>删除选中及文件</button>
                      <button className="link-btn" onClick={() => setLibChecked([])}>取消选择</button>
                    </div>
                  )}
                  {!rows.length ? (
                    <div className="empty empty-tall">
                      <Icon name="box" size={38} />
                      <strong>暂无符合条件的素材</strong>
                      <small>通过链接下载或视频号下载完成的文件会自动汇入此处</small>
                    </div>
                  ) : (
                    <div className="table-wrap">
                      <table className="data-table lib-table">
                        <colgroup>
                          <col style={{ width: 48 }} />
                          <col style={{ width: 76 }} />
                          <col style={{ width: 92 }} />
                          <col style={{ width: 112 }} />
                          <col />
                          <col style={{ width: 92 }} />
                          <col style={{ width: 132 }} />
                        </colgroup>
                        <thead><tr>
                          <th><input type="checkbox" aria-label="全选"
                            checked={rows.every((it) => libChecked.includes(it.id))}
                            onChange={(e) => setLibChecked(e.target.checked ? rows.map((it) => it.id) : [])} /></th>
                          <th>分类</th><th>平台</th><th>日期</th><th>标题 / 规范名称</th><th>大小</th><th className="tbl-ops">操作</th>
                        </tr></thead>
                        <tbody>
                          {rows.map((it: LibraryItem) => {
                            const checked = libChecked.includes(it.id)
                            return <tr key={it.id} data-checked={checked}>
                              <td><input type="checkbox" checked={checked} onChange={() => toggleCheck(libChecked, it.id, setLibChecked)} /></td>
                              <td><span className="hist-plat">{it.kind}</span></td>
                              <td><span className="hist-plat">{platformLabel(it.platform)}</span></td>
                              <td className="mono">{it.date}</td>
                              <td>
                                <div className="tbl-title" title={it.title}>{it.title}</div>
                                <div className="tbl-sub mono" title={it.standardName}>{it.standardName}</div>
                              </td>
                              <td>{formatSize(it.size)}</td>
                              <td className="tbl-ops">
                                <button className="link-btn" onClick={() => openPath(it.file)}>打开</button>
                                <button className="link-btn" onClick={() => openPath(it.file, true)}>文件夹</button>
                              </td>
                            </tr>
                          })}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>
              </section>
            </>
          )
        })()}

        {(page === 'caption' && visibleCaptions.length > 0) && (
          <>
            <section className="card" style={{ marginTop: 16 }}>
              <div className="card-head">
                <h2>口播拆解表</h2>
                <div className="head-ops">
                  <span>{visibleCaptions.length} 条</span>
                  <select className="model-select" style={{ width: 104, padding: '4px 8px' }}
                    value={capExportFormat} onChange={(e) => setCapExportFormat(e.target.value as 'csv' | 'txt')} title="导出格式">
                    <option value="csv">CSV 格式</option><option value="txt">TXT 格式</option>
                  </select>
                  <button className="btn btn-ghost btn-sm" disabled={!visibleCaptions.length} onClick={() => exportCaptions(visibleCaptions)}>
                    <Icon name="text" size={14} />导出全部 {capExportFormat.toUpperCase()}
                  </button>
                  <button className="btn btn-ghost btn-sm" disabled={!captions.length} onClick={() => setClearScope('caption')}>
                    <Icon name="trash" size={14} />清空记录
                  </button>
                </div>
              </div>
              <div className="card-body">
                {!!visibleCaptions.length && (
                  <div className="batch-bar">
                    <input type="checkbox" aria-label="全选文案"
                      checked={visibleCaptions.every((c) => capChecked.includes(c.id))}
                      onChange={(e) => setCapChecked(e.target.checked ? visibleCaptions.map((c) => c.id) : [])} />
                    <strong>已选 {capChecked.filter((id) => visibleCaptions.some((c) => c.id === id)).length} 项</strong>
                    <button className="btn btn-ghost btn-sm" disabled={!capChecked.length}
                      onClick={async () => {
                        const sel = visibleCaptions.filter((c) => capChecked.includes(c.id) && c.text)
                        for (const c of sel) await scAddFromText(c.text, c.title, c.url, c.platform)
                        setToast(`已归档 ${sel.length} 条到「文案整理」`)
                      }}>加入文案整理</button>
                    <button className="btn btn-ghost btn-sm" disabled={!capChecked.length}
                      onClick={() => exportCaptions(visibleCaptions.filter((c) => capChecked.includes(c.id)))}>导出选中</button>
                    <button className="btn btn-ghost btn-sm" disabled={!capChecked.length}
                      onClick={() => deleteSelected('caption', capChecked.filter((id) => visibleCaptions.some((c) => c.id === id)), '文案记录')}>删除选中</button>
                    <button className="link-btn" onClick={() => setCapChecked([])}>取消选择</button>
                  </div>
                )}
                {!visibleCaptions.length ? (
                  <div className="empty empty-tall">
                    <Icon name="text" size={38} />
                    <strong>暂无脚本条目</strong>
                    <small>上方批量提交链接后，口播文案会自动填入此表；可在右侧记录拆解备注</small>
                  </div>
                ) : (
                  <div className="table-wrap">
                    <table className="data-table script-table">
                      <colgroup>
                        <col style={{ width: 48 }} /><col style={{ width: 86 }} /><col style={{ width: 200 }} /><col />
                        <col style={{ width: 310 }} /><col style={{ width: 184 }} />
                      </colgroup>
                      <thead><tr>
                        <th><input type="checkbox" aria-label="全选"
                          checked={visibleCaptions.every((c) => capChecked.includes(c.id))}
                          onChange={(e) => setCapChecked(e.target.checked ? visibleCaptions.map((c) => c.id) : [])} /></th>
                        <th>平台</th><th>标题</th><th>口播文案</th><th>拆解备注（钩子 / 卖点 / CTA）</th><th>状态</th>
                      </tr></thead>
                      <tbody>
                        {visibleCaptions.map((c) => (
                          <tr key={c.id} data-checked={capChecked.includes(c.id)}>
                            <td><input type="checkbox" checked={capChecked.includes(c.id)} onChange={() => toggleCheck(capChecked, c.id, setCapChecked)} /></td>
                            <td><span className="hist-plat">{platformLabel(c.platform)}</span></td>
                            <td><div className="tbl-title" title={c.title}>{c.title || c.url}</div>
                              <div className="tbl-sub">{c.author || ''}</div></td>
                            <td>
                              {c.status === 'running' && <div className="bar"><i style={{ width: `${Math.min(100, Math.max(3, c.progress || 3))}%` }} /></div>}
                              <div className="tbl-note">{c.status === 'running' ? (c.step || '提取中…') : (c.text || c.error || '—')}</div>
                            </td>
                            <td><textarea className="note-input" rows={3} value={notes[c.id] || ''}
                              placeholder="记录钩子、痛点、卖点、转化话术…"
                              onChange={(e) => setNotes((m) => ({ ...m, [c.id]: e.target.value }))}
                              onBlur={() => api.saveScriptNote(c.id, notes[c.id] || '').catch(() => {})} /></td>
                            <td className="script-state-cell"><span className="task-state" data-status={c.status}>
                              {c.status === 'running' ? '提取中' : c.status === 'completed' ? '已完成' : '失败'}</span>
                              {c.status === 'completed' && <div className="state-ops">
                                <button className="link-btn" onClick={() => exportCaptions([c])}>单独导出</button>
                                <button className="link-btn" onClick={() => scAddFromText(c.text, c.title, c.url, c.platform)}>加入文案整理</button>
                              </div>}
                              <div className="state-ops"><button className="link-btn" onClick={() => deleteSelected('caption', [c.id], '文案记录')}>删除</button></div>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </section>
          </>
        )}


        {page === 'vtranslate' && (
          <>
            <section className="hero hero-compact">
              <h1>视频翻译 · 译文成片</h1>
              <p className="hero-sub">原音轨时间轴对齐 → 品牌术语纠错与 VAD 幻觉过滤 → 离线 Argos / AI 逐句精译（支持中、英、日、韩） → 译文硬字幕成片 + SRT/TXT。只叠加目标语言字幕，原片自带字幕保持原样，不重复原文。全程本地运行，不重配音、不改时间轴。</p>
            </section>
            <section className="card">
              <div className="card-head">
                <h2>选择视频</h2>
                <span>{vtState?.burn ? '译文硬字幕成片已就绪' : '缺少 ffmpeg'} · {vtState?.llmReady ? 'AI 精译已配置' : '离线 Argos 模式'}</span>
              </div>
              <div className="card-body">
                <div className="conv-toolbar" style={{ marginBottom: 12 }}>
                  <button className="btn btn-sm" onClick={fjLoadLibrary}>从下载目录载入素材</button>
                  <label className="btn btn-sm wm-upload">
                    <Icon name="external" size={14} />{vtUploading ? '上传中…' : '上传本地视频'}
                    <input type="file" multiple accept="video/*,audio/*" hidden disabled={vtUploading}
                      onChange={(e) => { const sel = Array.from(e.target.files || []); e.target.value = ''; if (sel.length) vtPickMulti(sel) }} />
                  </label>
                  {vtMsg && <span style={{ color: 'var(--accent)', fontSize: 12, fontWeight: 580 }}>{vtMsg}</span>}
                  <button className="btn btn-ghost btn-sm" style={{ marginLeft: 'auto' }} disabled={!vtSources.length}
                    onClick={() => {
                      setVtSources([]); setVtChecked([]); setVtPath(''); setVtFile(null)
                      setToast('已清空素材列表')
                    }}><Icon name="trash" size={14} />清空素材</button>
                </div>
                {vtSources.length > 0 && (
                  <>
                    <div className="batch-bar">
                      <input type="checkbox" aria-label="全选视频"
                        checked={vtSources.length > 0 && vtSources.every((f) => vtChecked.includes(f.path))}
                        onChange={(e) => setVtChecked(e.target.checked ? vtSources.map((f) => f.path) : [])} />
                      <strong>已选 {vtChecked.length} / {vtSources.length} 项</strong>
                      <button className="btn btn-ghost btn-sm" disabled={!vtChecked.length}
                        onClick={() => setVtChecked([])}>取消选择</button>
                      <button className="btn btn-danger btn-sm" disabled={!vtChecked.length}
                        onClick={() => {
                          const gone = new Set(vtChecked)
                          setVtSources((prev) => (prev || []).filter((f) => !gone.has(f.path)))
                          if (vtPath && gone.has(vtPath)) { setVtPath(''); setVtFile(null) }
                          setVtChecked([])
                          setToast(`已删除 ${gone.size} 个素材`)
                        }}><Icon name="trash" size={14} />删除选中</button>
                    </div>
                    <div className="pick-list">
                      {vtSources.slice(0, 80).map((f) => {
                        const on = vtChecked.includes(f.path)
                        return <div key={f.path} className="pick-item" data-checked={on}
                          onClick={() => { setVtPath(f.path); setVtFile(null) }}>
                          <input type="checkbox" checked={on} onChange={() => toggleCheck(vtChecked, f.path, setVtChecked)} onClick={(e) => e.stopPropagation()} />
                          <span className="pick-name" title={f.name}>{f.name}</span>
                          <small>{formatSize(f.size)}</small>
                          <button className="btn btn-ghost btn-sm" title="删除该素材" onClick={(e) => {
                            e.stopPropagation()
                            setVtSources((prev) => (prev || []).filter((x) => x.path !== f.path))
                            setVtChecked((prev) => prev.filter((x) => x !== f.path))
                            if (vtPath === f.path) { setVtPath(''); setVtFile(null) }
                            setToast('已删除 1 个素材')
                          }}>删除</button>
                        </div>
                      })}
                    </div>
                  </>
                )}
                <div className="conv-panel">
                  <div className="conv-field"><label>原文来源</label>
                    <select className="model-select" value={vtSource} onChange={(e) => setVtSource(e.target.value)}>
                      {(vtState?.sources || [{ id: 'auto', label: '自动' }]).map((s) => <option key={s.id} value={s.id}>{s.label}</option>)}
                    </select>
                  </div>
                  <div className="conv-field"><label>目标语言</label>
                    <select className="model-select" value={vtTarget} onChange={(e) => setVtTarget(e.target.value)}>
                      <option value="auto">自动（外语译中 / 中文译英）</option>
                      {(vtState?.langs || []).map((l) => <option key={l.id} value={l.id}>{l.label}</option>)}
                    </select>
                  </div>
                  <div className="conv-field"><label>语音识别模型</label>
                    <select className="model-select" value={vtModel} onChange={(e) => setVtModel(e.target.value)}>
                      <option value="tiny">极速 tiny</option><option value="base">均衡 base（推荐）</option><option value="small">精准 small</option>
                    </select>
                  </div>
                  <div className="conv-field"><label>翻译引擎</label>
                    <select className="model-select" value={vtEngine} onChange={(e) => setVtEngine(e.target.value)}>
                      {(vtState?.engines || [{ id: 'auto', label: '自动' }]).map((s) => <option key={s.id} value={s.id}>{s.label}</option>)}
                    </select>
                  </div>
                  <div className="conv-field"><label>输出方式</label>
                    <select className="model-select" value={vtOutput} onChange={(e) => setVtOutput(e.target.value)}>
                      {(vtState?.outputs || [{ id: 'all', label: '全套' }]).map((s) => <option key={s.id} value={s.id}>{s.label}</option>)}
                    </select>
                  </div>
                  <div className="conv-field"><label>单条最大字数</label>
                    <input className="model-select" type="number" min={12} max={60} value={vtMaxChars} onChange={(e) => setVtMaxChars(Number(e.target.value) || 26)} />
                  </div>
                  <div className="conv-field"><label>字幕字号（像素，0 = 按画面自适应）</label>
                    <input className="model-select" type="number" min={0} max={120} value={vtFontSize} onChange={(e) => setVtFontSize(Math.max(0, Math.min(120, Number(e.target.value) || 0)))} />
                  </div>
                </div>
                <div style={{ display: 'flex', gap: 22, flexWrap: 'wrap', marginTop: 12 }}>
                  <label className="check-row"><input type="checkbox" checked={vtVad} onChange={(e) => setVtVad(e.target.checked)} /><span>启用 VAD 幻觉过滤（剔除无语音段的误识别字幕）</span></label>
                  <label className="check-row"><input type="checkbox" checked={vtBilingual} onChange={(e) => setVtBilingual(e.target.checked)} /><span>SRT / TXT 同时导出原文对照（默认仅译文）</span></label>
                  <label className="check-row"><input type="checkbox" checked={vtAvoidBurned} onChange={(e) => setVtAvoidBurned(e.target.checked)} /><span>避开原片自带硬字幕（译文字幕整体上移，不压住原字幕）</span></label>
                </div>
                <p className="conv-note">成片只烧录目标语言字幕（如英译中只显示中文），原片自带的外文字幕原样保留；开启避让后译文位于原字幕上方，不再叠加重复原文。日语 / 韩语使用下方配置的 AI 精译接口。</p>
                <div className="conv-toolbar" style={{ marginTop: 14 }}>
                  <button className="btn" disabled={vtBusy || !vtPath} onClick={vtStart}>
                    <Icon name="sparkle" size={15} />{vtBusy ? '提交中…' : '开始翻译并生成成片'}
                  </button>
                  {vtMsg && <small className="conv-msg">{vtMsg}</small>}
                </div>
                <p className="conv-note">
                  离线翻译：{vtState?.models.en2zh && vtState?.models.zh2en ? '中英双向已就绪（随完整绿色版内置）' : '翻译模型文件缺失，请重新解压完整绿色版'} · 输出目录：<code>{vtState?.outDir || 'data\\vtranslate\\output'}</code>
                </p>
              </div>
            </section>

            <section className="card" style={{ marginTop: 16 }}>
              <div className="card-head"><h2>术语表 · AI 文字纠错与逐句精译接口</h2><span>同一 OpenAI 兼容端点，留空则纯离线</span></div>
              <div className="card-body">
                <div className="vt-cfg-grid">
                  <div className="vt-cfg-col">
                    <div className="conv-field" style={{ flex: 1 }}>
                      <label>品牌 / 行业术语纠正（错词=对词，每行一条）</label>
                      <textarea className="model-select" style={{ flex: 1, minHeight: 150, fontFamily: 'monospace', resize: 'vertical' }}
                        value={Object.entries(vtGlossary).map(([k, v]) => `${k}=${v}`).join('\n')}
                        onChange={(e) => {
                          const d: Record<string, string> = {}
                          e.target.value.split('\n').forEach((line) => {
                            const i = line.indexOf('=')
                            if (i > 0 && line.slice(0, i).trim()) d[line.slice(0, i).trim()] = line.slice(i + 1).trim()
                          })
                          setVtGlossary(d)
                        }} />
                    </div>
                    <div className="conv-toolbar" style={{ marginTop: 10 }}>
                      <button className="btn btn-sm" onClick={vtSaveGlossary}>保存术语表</button>
                    </div>
                  </div>
                  <div className="vt-cfg-col">
                    <div className="conv-field" style={{ flex: 1 }}>
                      <label>AI 精译接口（OpenAI 兼容，留空则纯离线）</label>
                      <input className="model-select" placeholder="Base URL，如 https://api.deepseek.com/v1" value={vtLlm.baseUrl} onChange={(e) => setVtLlm({ ...vtLlm, baseUrl: e.target.value })} />
                      <input className="model-select" style={{ marginTop: 8 }} type="password" placeholder="API Key" value={vtLlm.apiKey} onChange={(e) => setVtLlm({ ...vtLlm, apiKey: e.target.value })} />
                      <input className="model-select" style={{ marginTop: 8 }} placeholder="模型名，如 deepseek-chat" value={vtLlm.model} onChange={(e) => setVtLlm({ ...vtLlm, model: e.target.value })} />
                    </div>
                    <div className="conv-toolbar" style={{ marginTop: 10 }}>
                      <button className="btn btn-sm" onClick={vtSaveLlmCfg}>保存接口配置</button>
                    </div>
                  </div>
                </div>
                <div style={{ borderTop: '1px solid var(--border)', marginTop: 14, paddingTop: 14 }}>
                  <div className="card-head" style={{ marginBottom: 8 }}><h3 style={{ margin: 0, fontSize: 14 }}>AI 文字纠错接口</h3><span>纠正同音字 / 专名 / 标点，不改时间轴；也可外部调用 <code>POST /api/vtranslate/proofread</code></span></div>
                  <div className="conv-panel">
                    <div className="conv-field"><label>待纠错文字</label>
                      <textarea className="model-select" style={{ height: 76 }} value={vtProofIn} onChange={(e) => setVtProofIn(e.target.value)} />
                    </div>
                    <div className="conv-field"><label>纠错结果</label>
                      <textarea className="model-select" style={{ height: 76 }} readOnly value={vtProofOut} />
                    </div>
                  </div>
                  <div className="conv-toolbar" style={{ marginTop: 10 }}>
                    <button className="btn btn-sm" disabled={vtProofBusy} onClick={vtProofText}>{vtProofBusy ? '纠错中…' : '调用 AI 纠错'}</button>
                    {vtProofOut && <button className="link-btn" onClick={() => { navigator.clipboard?.writeText(vtProofOut); setToast('已复制纠错结果') }}>复制结果</button>}
                  </div>
                </div>
              </div>
            </section>

            <section className="card" style={{ marginTop: 16 }}>
              <div className="card-head">
                <h2>翻译任务与成片</h2>
                <div className="head-ops">
                  <span>{vtState?.tasks.length || 0} 项</span>
                  <button className="btn btn-ghost btn-sm" disabled={!vtState?.tasks.length} onClick={() => setClearScope('vtranslate')}><Icon name="trash" size={14} />清空记录</button>
                </div>
              </div>
              <div className="card-body">
                {!!vtState?.tasks.length && (
                  <div className="batch-bar">
                    <input type="checkbox" aria-label="全选翻译任务"
                      checked={vtState.tasks.every((t) => vtTaskChecked.includes(t.id))}
                      onChange={(e) => setVtTaskChecked(e.target.checked ? vtState.tasks.map((t) => t.id) : [])} />
                    <strong>已选 {vtTaskChecked.filter((id) => vtState.tasks.some((t) => t.id === id)).length} 项</strong>
                    <button className="btn btn-ghost btn-sm" disabled={!vtTaskChecked.length}
                      onClick={() => deleteSelected('vtranslate', vtTaskChecked.filter((id) => vtState.tasks.some((t) => t.id === id)), '翻译任务')}>删除选中</button>
                    <button className="btn btn-danger btn-sm" disabled={!vtTaskChecked.length}
                      onClick={() => deleteSelected('vtranslate', vtTaskChecked.filter((id) => vtState.tasks.some((t) => t.id === id)), '翻译任务及文件', true)}>删除选中及文件</button>
                    <button className="link-btn" onClick={() => setVtTaskChecked([])}>取消选择</button>
                  </div>
                )}
                {!vtState?.tasks.length ? (
                  <div className="empty empty-tall"><Icon name="text" size={36} /><strong>暂无翻译任务</strong><small>勾选素材后点「开始翻译并生成成片」</small></div>
                ) : (
                  <div className="conv-task-list">
                    {vtState.tasks.map((t) => (
                      <div className="conv-task" key={t.id} data-checked={vtTaskChecked.includes(t.id)}>
                        <div className="conv-task-head">
                          <input type="checkbox" aria-label="勾选翻译任务" checked={vtTaskChecked.includes(t.id)}
                            onChange={() => toggleCheck(vtTaskChecked, t.id, setVtTaskChecked)} />
                          <span className="conv-task-title" title={t.name}>{t.name}</span>
                          <span className="task-state" data-status={t.status === 'completed' ? 'completed' : t.status === 'running' ? 'running' : 'failed'}>
                            {t.status === 'running' ? '处理中' : t.status === 'completed' ? '已完成' : '失败'}
                          </span>
                        </div>
                        <div className="bar"><i style={{ width: `${Math.min(100, Math.max(0, t.percent || 0))}%` }} /></div>
                        <div className="conv-task-meta">
                          <span>{t.step} · {Math.round(t.percent || 0)}%</span>
                          {t.usedSource && <span>来源：{t.usedSource}（{t.segments} 句）</span>}
                          {t.usedEngine && <span>引擎：{t.usedEngine}</span>}
                        </div>
                        {t.status === 'completed' && <div className="conv-task-meta" style={{ marginTop: 6 }}>
                          {t.mp4 && <button className="link-btn" onClick={() => openPath(t.mp4!)}>打开译文硬字幕成片</button>}
                          {t.srt && <button className="link-btn" onClick={() => openPath(t.srt!)}>SRT</button>}
                          {t.txt && <button className="link-btn" onClick={() => openPath(t.txt!)}>TXT</button>}
                          <button className="link-btn" onClick={() => openPath(t.out, true)}>所在文件夹</button>
                        </div>}
                        {t.error && <div className="conv-task-err">{t.error}</div>}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </section>
          </>
        )}

        {page === 'workbench' && (
          <>
            <section className="hero hero-compact">
              <h1>剪辑工作台</h1>
              <p className="hero-sub">整合混剪、调整、字幕、转换、音频、审片六大本地能力。算法独立实现，全部走本机 FFmpeg / PDF / 图像内核，素材不出本地。</p>
            </section>
            <section className="card">
              <div className="card-head"><h2>功能选择</h2><span>点击卡片按钮切换参数</span></div>
              <div className="card-body">
                <div className="fj-mod-grid">
                  {(fjState?.modules || []).map((m) => (
                    <div key={m.id} className="fj-mod-card" data-active={fjModule === m.id}>
                      <div className="fj-mod-top">
                        <strong>{m.name}</strong>
                        <small>{m.desc}</small>
                      </div>
                      <button type="button" className={`btn btn-sm ${fjModule === m.id ? '' : 'btn-ghost'} fj-mod-btn`}
                        onClick={() => { setFjModule(m.id); setFjParams({}); setFjMsg('') }}>
                        {fjModule === m.id ? '已选中' : '进入功能'}
                      </button>
                    </div>
                  ))}
                </div>
              </div>
            </section>
            <section className="card" style={{ marginTop: 16 }}>
              <div className="card-head"><h2>{(fjState?.modules || []).find((m) => m.id === fjModule)?.name || '参数'} · 参数与素材</h2><span>{fjMsg}</span></div>
              <div className="card-body">
                <div className="conv-toolbar" style={{ marginBottom: 10 }}>
                  <button className="btn btn-sm" onClick={fjLoadLibrary}>从下载目录载入</button>
                  <label className="btn btn-sm wm-upload">
                    <Icon name="external" size={14} />{fjUploading ? '上传中…' : '添加本地文件'}
                    <input type="file" multiple accept="video/*,audio/*,image/*,.pdf,application/pdf" hidden disabled={fjUploading} onChange={async (e) => {
                      // FileList 是活对象：必须先拷贝成静态数组再清空 input.value，否则文件列表会被清空
                      const sel = Array.from(e.target.files || [])
                      e.target.value = ''
                      if (!sel.length) { setToast('未选择文件'); return }
                      setFjUploading(true)
                      setFjMsg(`正在导入 0 / ${sel.length}…`)
                      const parts: { name: string; path: string; size: number }[] = []
                      try {
                        const r = await api.fjUpload(sel, (done, total, name) => {
                          setFjMsg(`正在导入 ${done} / ${total}：${name}${done === total ? '（完成，正在刷新列表）' : ''}`)
                        })
                        const added = r.files || []
                        parts.push(...added)
                        const paths = added.map((f) => f.path)
                        if (paths.length) {
                          setFjFiles((prev) => Array.from(new Set([...prev, ...paths])))
                          setVtSources((prev) => [...added.map((f) => ({ name: f.name, path: f.path, size: f.size, at: Date.now() })), ...(prev || []).filter((x) => !paths.includes(x.path))])
                          setFjMsg(`已添加 ${paths.length} 个本地素材`)
                          setToast(`已添加 ${paths.length} 个本地素材`)
                        } else {
                          setFjMsg('')
                          setToast('未收到上传文件')
                        }
                      } catch (err) {
                        // 保留已成功导入的部分，避免大批量中单个失败导致全部丢失
                        if (parts.length) {
                          const okPaths = parts.map((f) => f.path)
                          setFjFiles((prev) => Array.from(new Set([...prev, ...okPaths])))
                          setVtSources((prev) => [...parts.map((f) => ({ name: f.name, path: f.path, size: f.size, at: Date.now() })), ...(prev || []).filter((x) => !okPaths.includes(x.path))])
                        }
                        setFjMsg('')
                        const msg = (err as Error).message || '添加本地文件失败'
                        setError(msg)
                        setToast(msg)
                      } finally {
                        setFjUploading(false)
                      }
                    }} />
                  </label>
                  <button className="btn btn-ghost btn-sm" onClick={() => {
                    if (!vtSources.length && !fjFiles.length) { setToast('当前没有可清空的素材'); return }
                    setFjFiles([]); setVtSources([]); setFjMsg('已清空素材'); setToast('已清空工作台素材')
                  }}><Icon name="trash" size={14} />清空素材</button>
                </div>
                {vtSources.length > 0 && (
                  <>
                    <div className="batch-bar" style={{ marginBottom: 8 }}>
                      <input type="checkbox" aria-label="全选工作台素材"
                        checked={vtSources.length > 0 && vtSources.every((f) => fjFiles.includes(f.path))}
                        onChange={(e) => setFjFiles(e.target.checked ? vtSources.map((f) => f.path) : [])} />
                      <strong>已选 {fjFiles.filter((p) => vtSources.some((f) => f.path === p)).length} / {vtSources.length} 个素材</strong>
                      <button className="btn btn-ghost btn-sm" disabled={!fjFiles.length}
                        onClick={() => { setFjFiles([]); setToast('已取消选择') }}>取消选择</button>
                      <button className="btn btn-danger btn-sm" disabled={!fjFiles.length}
                        onClick={() => {
                          const n = fjFiles.filter((p) => vtSources.some((f) => f.path === p)).length
                          setVtSources((prev) => (prev || []).filter((f) => !fjFiles.includes(f.path)))
                          setFjFiles([])
                          setFjMsg(`已删除 ${n} 个素材`)
                          setToast(`已删除 ${n} 个素材`)
                        }}>删除选中</button>
                    </div>
                    <div style={{ maxHeight: 220, overflow: 'auto', border: '1.5px solid var(--control-border)', borderRadius: 10, padding: 6, marginBottom: 10, background: 'var(--control-bg)' }}>
                      {vtSources.slice(0, 120).map((f) => {
                        const on = fjFiles.includes(f.path)
                        const isVideo = /\.(mp4|mov|mkv|webm|avi|m4v)$/i.test(f.name)
                        const thumb = isVideo ? `/api/thumb?file=${encodeURIComponent(f.path)}` : ''
                        return <div key={f.path} className="pick-item" data-checked={on}
                          onClick={() => setFjFiles(on ? fjFiles.filter((x) => x !== f.path) : [...fjFiles, f.path])}
                          style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '7px 9px', marginBottom: 3, border: on ? '1.5px solid var(--select-ring)' : '1px solid var(--line)', borderRadius: 8, cursor: 'pointer', background: on ? 'var(--accent-soft)' : 'transparent', color: 'var(--ink)' }}>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0, flex: 'none' }}>
                            <input type="checkbox" aria-label={`勾选 ${f.name}`} checked={on}
                              onChange={() => setFjFiles(on ? fjFiles.filter((x) => x !== f.path) : [...fjFiles, f.path])}
                              onClick={(e) => e.stopPropagation()} />
                            {thumb && <img src={thumb} alt="" loading="lazy" style={{ width: 54, height: 32, objectFit: 'cover', borderRadius: 6, background: 'var(--control-bg)' }}
                              onError={(e) => { e.currentTarget.style.display = 'none' }} />}
                          </div>
                          <span style={{ flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={f.name}>{f.name}</span>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flex: '0 0 auto' }}>
                            <small style={{ color: 'var(--muted)', flex: 'none' }}>{formatSize(f.size)}</small>
                            <button className="btn btn-ghost btn-sm" title="删除该素材" style={{ flex: 'none' }} onClick={(e) => {
                              e.stopPropagation()
                              setVtSources((prev) => (prev || []).filter((x) => x.path !== f.path))
                              setFjFiles((prev) => prev.filter((x) => x !== f.path))
                              setToast('已删除 1 个素材')
                            }}><Icon name="trash" size={13} />删除</button>
                          </div>
                        </div>
                      })}
                    </div>
                  </>
                )}
                <div className="conv-panel">
                  <div className="conv-field">
                    <label>输出目录</label>
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                      <input
                        className="model-select"
                        style={{ maxWidth: 420 }}
                        value={fjExportDir}
                        placeholder="留空则输出到默认下载目录"
                        spellCheck={false}
                        onChange={(e) => setFjExportDir(e.target.value)}
                      />
                      <button type="button" className="btn btn-ghost btn-sm" onClick={() => fjPickDir('export')}>
                        <Icon name="folder" size={14} />选择目录
                      </button>
                    </span>
                  </div>
                  {fjModule === 'montage' && <>
                    <div className="conv-field"><label>混剪方式</label>
                      <span style={{ display: 'inline-flex', gap: 6 }}>
                        {[['interleave', '穿插'], ['sequential', '首尾相接']].map(([v, label]) => (
                          <button key={v} type="button" className={`btn btn-sm ${(fjParams.mixMode || 'interleave') === v ? '' : 'btn-ghost'}`}
                            onClick={() => setFjParams({ ...fjParams, mixMode: v })}>{label}</button>
                        ))}
                      </span>
                    </div>
                    {(fjParams.mixMode || 'interleave') === 'interleave' && <>
                      <div className="conv-field"><label>合成顺序</label>
                        <span style={{ display: 'inline-flex', gap: 6 }}>
                          {[['order', '顺序'], ['shuffle', '乱序']].map(([v, label]) => (
                            <button key={v} type="button" className={`btn btn-sm ${(fjParams.order || 'order') === v ? '' : 'btn-ghost'}`}
                              onClick={() => setFjParams({ ...fjParams, order: v })}>{label}</button>
                          ))}
                        </span>
                      </div>
                      <div className="conv-field"><label>取段方式</label>
                        <span style={{ display: 'inline-flex', gap: 6 }}>
                          {[['fixed', '不看镜头'], ['shot', '看镜头']].map(([v, label]) => (
                            <button key={v} type="button" className={`btn btn-sm ${(fjParams.segmentMode || 'fixed') === v ? '' : 'btn-ghost'}`}
                              onClick={() => setFjParams({ ...fjParams, segmentMode: v })}>{label}</button>
                          ))}
                        </span>
                      </div>
                      <div className="conv-field"><label>节奏</label>
                        <span style={{ display: 'inline-flex', gap: 6 }}>
                          {[['fast', '快'], ['medium', '适中'], ['slow', '舒缓']].map(([v, label]) => (
                            <button key={v} type="button" className={`btn btn-sm ${(fjParams.pace || 'medium') === v ? '' : 'btn-ghost'}`}
                              onClick={() => setFjParams({ ...fjParams, pace: v })}>{label}</button>
                          ))}
                        </span>
                      </div>
                      <div className="conv-field"><label>单个视频时长（秒）</label>
                        <input className="model-select" type="number" min={0.5} max={30} step={0.5}
                          value={Number(fjParams.clipLen || ({ fast: 2, medium: 3.5, slow: 5 }[String(fjParams.pace || 'medium')] || 3.5))}
                          onChange={(e) => setFjParams({ ...fjParams, clipLen: Math.max(0.5, Number(e.target.value) || 3.5) })} />
                      </div>
                    </>}
                    <div className="conv-field"><label>跳过废片</label>
                      <label className="check-row" style={{ margin: 0 }}>
                        <input type="checkbox" checked={!!fjParams.skipBad}
                          onChange={(e) => setFjParams({ ...fjParams, skipBad: e.target.checked })} />
                        <span>自动剔除黑屏、定格与长静音片段</span>
                      </label>
                    </div>
                    <div className="conv-field"><label>画面填充</label>
                      <span style={{ display: 'inline-flex', gap: 6 }}>
                        {[['blur', '模糊背景'], ['black', '黑边'], ['keep', '原比例']].map(([v, label]) => (
                          <button key={v} type="button" className={`btn btn-sm ${(fjParams.fill || 'keep') === v ? '' : 'btn-ghost'}`}
                            onClick={() => setFjParams({ ...fjParams, fill: v })}>{label}</button>
                        ))}
                      </span>
                    </div>
                    <div className="conv-field"><label>静音导出</label>
                      <label className="check-row" style={{ margin: 0 }}>
                        <input type="checkbox" checked={!!fjParams.mute}
                          onChange={(e) => setFjParams({ ...fjParams, mute: e.target.checked })} />
                        <span>去掉素材原声，方便后期配音</span>
                      </label>
                    </div>
                    <div className="conv-field"><label>镜头分析比例</label>
                      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
                        <input type="range" min={20} max={100} step={10} value={Math.round(Number(fjParams.analyzeRatio || 0.6) * 100)}
                          onChange={(e) => setFjParams({ ...fjParams, analyzeRatio: Number(e.target.value) / 100 })} />
                        <strong>{Math.round(Number(fjParams.analyzeRatio || 0.6) * 100)}%</strong>
                        <button type="button" className="btn btn-sm" disabled={fjAnalyzing || !fjFiles.length} onClick={fjRunAnalyze}>
                          {fjAnalyzing ? '分析中…' : '分析镜头'}
                        </button>
                        {fjAnalyze && <small>可合成数量：{fjAnalyze.count}</small>}
                      </span>
                    </div>
                    <div className="conv-field"><label>转场效果</label>
                      <select className="model-select" value={String(fjParams.transition || 'none')} onChange={(e) => setFjParams({ ...fjParams, transition: e.target.value })}>
                        <option value="none">无转场（硬切）</option>
                        <option value="fade">交叉叠化（淡入淡出）</option>
                        <option value="fadeblack">黑场淡变</option>
                        <option value="slideleft">左滑推入</option>
                        <option value="wipeleft">横向擦除</option>
                        <option value="smoothleft">平滑推进</option>
                      </select>
                    </div>
                    {fjParams.transition && fjParams.transition !== 'none' && <div className="conv-field"><label>转场时长（秒）</label>
                      <input className="model-select" type="number" min={0.2} max={2} step={0.1} value={Number(fjParams.transitionDur || 0.6)} onChange={(e) => setFjParams({ ...fjParams, transitionDur: Math.max(0.2, Math.min(2, Number(e.target.value) || 0.6)) })} />
                    </div>}
                  </>}
                  {fjModule === 'filter' && <>
                    <div className="conv-field"><label>调整模式</label>
                      <select className="model-select" value={String(fjParams.mode || 'denoise_pause')} onChange={(e) => setFjParams({ ...fjParams, mode: e.target.value })}>
                        <option value="denoise_pause">去停顿 / 去口误</option><option value="loudnorm">响度归一化（-14 LUFS）</option>
                        <option value="black">检测黑帧</option><option value="freeze">检测定格</option><option value="shots">镜头列表</option>
                      </select>
                    </div>
                    {(!fjParams.mode || fjParams.mode === 'denoise_pause') && <div className="conv-field"><label>去停顿力度</label>
                      <select className="model-select" value={String(fjParams.level || 'balanced')} onChange={(e) => setFjParams({ ...fjParams, level: e.target.value })}>
                        <option value="gentle">稳健（保留 0.55s 以上停顿）</option><option value="balanced">精炼（0.28s，推荐）</option><option value="tight">紧凑（0.15s）</option>
                      </select>
                    </div>}
                  </>}
                  {fjModule === 'subtitle' && <>
                    <p className="conv-note" style={{ marginTop: 0 }}>本地提取直接对音轨做语音识别（内嵌软字幕优先，无音轨时才回退画面 OCR），不依赖固定字幕位置；繁体自动转简体，不含翻译。译文硬字幕成片请使用「视频翻译」。</p>
                    <div className="conv-field"><label>输出格式</label>
                      <select className="model-select" value={String(fjParams.format || 'all')} onChange={(e) => setFjParams({ ...fjParams, format: e.target.value })}>
                        <option value="all">SRT + ASS + TXT（全部）</option>
                        <option value="srt">仅 SRT 时间轴字幕</option>
                        <option value="ass">仅 ASS 可烧录字幕</option>
                        <option value="txt">仅 TXT 口播文案</option>
                      </select>
                    </div>
                    {(fjParams.format === 'ass' || !fjParams.format || fjParams.format === 'all') && <div className="conv-field"><label>ASS 字幕字号（像素，0 = 默认 44）</label>
                      <input className="model-select" type="number" min={0} max={120} value={Number(fjParams.fontSize || 0)} onChange={(e) => setFjParams({ ...fjParams, fontSize: Math.max(0, Math.min(120, Number(e.target.value) || 0)) })} />
                    </div>}
                  </>}
                  {fjModule === 'convert' && <>
                    {!fjFiles.length && <p className="conv-note" style={{ marginTop: 0 }}>支持视频、PDF 与图片：添加文件后自动切换对应选项（PDF 转图片 / 拆成单页 / 合并，图片转格式 / 压小一点，视频格式与画面比例）。</p>}
                    {fjMediaKind === 'pdf' && <>
                      <div className="conv-field"><label>PDF 功能</label>
                        <select className="model-select" value={String(fjParams.pdfAction || 'to_images')} onChange={(e) => setFjParams({ ...fjParams, pdfAction: e.target.value })}>
                          <option value="to_images">转成图片（JPG / PNG）</option><option value="split">拆成单页 PDF</option><option value="merge">合并多个 PDF</option>
                        </select>
                      </div>
                      {(fjParams.pdfAction || 'to_images') === 'to_images' && <>
                        <div className="conv-field"><label>图片格式</label>
                          <select className="model-select" value={String(fjParams.pdfImageFormat || 'jpg')} onChange={(e) => setFjParams({ ...fjParams, pdfImageFormat: e.target.value })}>
                            <option value="jpg">JPG</option><option value="png">PNG</option>
                          </select>
                        </div>
                        <div className="conv-field"><label>清晰度 DPI</label>
                          <select className="model-select" value={String(fjParams.dpi || 120)} onChange={(e) => setFjParams({ ...fjParams, dpi: Number(e.target.value) })}>
                            <option value="96">普通 96</option><option value="120">清晰 120（推荐）</option><option value="150">高清 150</option><option value="200">超清 200</option>
                          </select>
                        </div>
                      </>}
                      {fjParams.pdfAction === 'merge' && <p className="conv-note">请一次添加两个以上 PDF 文件，按添加顺序合并为一份。</p>}
                    </>}
                    {fjMediaKind === 'image' && <>
                      <div className="conv-field"><label>图片功能</label>
                        <select className="model-select" value={String(fjParams.imgAction || 'format')} onChange={(e) => setFjParams({ ...fjParams, imgAction: e.target.value })}>
                          <option value="format">转格式（JPG / PNG / ICO / PDF）</option><option value="compress">压小一点</option>
                        </select>
                      </div>
                      <div className="conv-field"><label>{fjParams.imgAction === 'compress' ? '输出格式' : '目标格式'}</label>
                        <select className="model-select" value={String(fjParams.imgFormat || (fjParams.imgAction === 'compress' ? 'jpg' : 'png'))} onChange={(e) => setFjParams({ ...fjParams, imgFormat: e.target.value })}>
                          <option value="jpg">JPG</option><option value="png">PNG</option><option value="ico">ICO</option><option value="pdf">PDF</option><option value="webp">WebP</option>
                        </select>
                      </div>
                      {(fjParams.imgAction || 'format') === 'compress' && (
                        <div className="conv-field"><label>目标大小（KB）</label>
                          <input className="model-select" type="number" min={5} max={20000} value={Number(fjParams.targetKB || 80)} onChange={(e) => setFjParams({ ...fjParams, targetKB: Number(e.target.value) || 80 })} />
                        </div>
                      )}
                    </>}
                    {fjMediaKind === 'video' && <>
                      <div className="conv-field"><label>目标格式</label>
                        <select className="model-select" value={String(fjParams.format || 'mp4')} onChange={(e) => setFjParams({ ...fjParams, format: e.target.value })}>
                          <option value="mp4">MP4 (H.264)</option><option value="mov">MOV</option><option value="mkv">MKV</option><option value="webm">WebM</option><option value="mp3">MP3</option><option value="wav">WAV</option>
                        </select>
                      </div>
                      <div className="conv-field"><label>画面比例</label>
                        <select className="model-select" value={String(fjParams.aspect || 'keep')} onChange={(e) => setFjParams({ ...fjParams, aspect: e.target.value })}>
                          <option value="keep">保持原比例</option><option value="9:16">9:16 竖屏黑边</option><option value="9:16_blur">9:16 竖屏模糊背景</option><option value="16:9">16:9 横屏</option><option value="1:1">1:1 方形</option>
                        </select>
                      </div>
                    </>}
                  </>}
                  {fjModule === 'miyin' && <>
                    <div className="conv-field"><label>音频功能</label>
                      <span style={{ display: 'inline-flex', gap: 6, flexWrap: 'wrap' }}>
                        {[['extract', '提取音频'], ['normalize', '音量统一'], ['denoise', '降噪'], ['separate_both', '人声分离']].map(([v, label]) => (
                          <button key={v} type="button" className={`btn btn-sm ${(fjParams.mode || 'denoise') === v ? '' : 'btn-ghost'}`}
                            onClick={() => setFjParams({ ...fjParams, mode: v })}>{label}</button>
                        ))}
                      </span>
                    </div>
                    {(fjParams.mode || 'denoise') === 'separate_both' && (
                      <div className="conv-field"><label>分离输出</label>
                        <span style={{ display: 'inline-flex', gap: 6 }}>
                          {[['separate_vocal', '只要人声'], ['separate_music', '只要配乐'], ['separate_both', '两份都要（各存一个 WAV）']].map(([v, label]) => (
                            <button key={v} type="button" className={`btn btn-sm ${(fjParams.mode || 'separate_both') === v ? '' : 'btn-ghost'}`}
                              onClick={() => setFjParams({ ...fjParams, mode: v })}>{label}</button>
                          ))}
                        </span>
                      </div>
                    )}
                    {!String(fjParams.mode || 'denoise').startsWith('separate') && fjParams.mode !== 'denoise_video' && <>
                      <div className="conv-field"><label>输出格式</label>
                        <select className="model-select" value={String(fjParams.format || 'mp3')} onChange={(e) => setFjParams({ ...fjParams, format: e.target.value })}>
                          <option value="mp3">MP3（192kbps，推荐）</option><option value="wav">WAV（无损）</option>
                          <option value="m4a">M4A（AAC）</option><option value="flac">FLAC（无损压缩）</option>
                          <option value="ogg">OGG（Vorbis）</option><option value="aac">AAC</option>
                        </select>
                      </div>
                    </>}
                    {(fjParams.mode || 'denoise') === 'denoise' && <div className="conv-field"><label>降噪强度</label>
                      <select className="model-select" value={String(fjParams.level || 'standard')} onChange={(e) => setFjParams({ ...fjParams, level: e.target.value })}>
                        <option value="gentle">轻度（保留环境声）</option><option value="standard">标准（口播推荐）</option><option value="strong">强力（嘈杂环境）</option>
                      </select>
                    </div>}
                    <p className="conv-note">音量统一按 -14 LUFS / -1.5 dBTP 批量校准；人声分离采用本机中心声道与语音频段法，输出 WAV，无需下载 64MB 模型；全部在本机 FFmpeg 完成。</p>
                  </>}
                  {fjModule === 'review' && <>
                    <div className="conv-field"><label>审片范围</label>
                      <label className="check-row" style={{ margin: 0 }}>
                        <input type="checkbox" checked={!!fjParams.scanAsr}
                          onChange={(e) => setFjParams({ ...fjParams, scanAsr: e.target.checked })} />
                        <span>深度合规扫描（无内嵌字幕时再跑本地 FunASR，耗时较长）</span>
                      </label>
                    </div>
                    <p className="conv-note">逐条排队检查声音、画面（黑屏 / 定格 / 静音）、响度与竖横屏，命中风险或异常标记为「要你看」，其余为「可以发」，输出 Markdown + JSON 报告。</p>
                  </>}
                </div>
                <div className="conv-toolbar" style={{ marginTop: 14 }}>
                  <button className="btn" disabled={fjBusy} onClick={fjRun}><Icon name="sparkle" size={15} />{fjBusy ? '提交中…' : '开始执行'}</button>
                </div>
              </div>
            </section>
            <section className="card" style={{ marginTop: 16 }}>
              <div className="card-head">
                <h2>工作台任务</h2>
                <div className="head-ops">
                  <span>{fjState?.tasks.length || 0} 项</span>
                  <button className="btn btn-ghost btn-sm" disabled={!fjState?.tasks.length} onClick={() => setClearScope('fjkit')}><Icon name="trash" size={14} />清空记录</button>
                </div>
              </div>
              <div className="card-body">
                {!!fjState?.tasks.length && (
                  <div className="batch-bar">
                    <input type="checkbox" aria-label="全选工作台任务"
                      checked={fjState.tasks.every((t) => fjChecked.includes(t.id))}
                      onChange={(e) => setFjChecked(e.target.checked ? fjState.tasks.map((t) => t.id) : [])} />
                    <strong>已选 {fjChecked.filter((id) => fjState.tasks.some((t) => t.id === id)).length} 项</strong>
                    <button className="btn btn-ghost btn-sm" disabled={!fjChecked.length}
                      onClick={() => deleteSelected('fjkit', fjChecked.filter((id) => fjState.tasks.some((t) => t.id === id)), '工作台任务')}>删除选中记录</button>
                    <button className="btn btn-danger btn-sm" disabled={!fjChecked.length}
                      onClick={() => deleteSelected('fjkit', fjChecked.filter((id) => fjState.tasks.some((t) => t.id === id)), '工作台任务及文件', true)}>删除选中及文件</button>
                    <button className="link-btn" onClick={() => setFjChecked([])}>取消选择</button>
                  </div>
                )}
                {!fjState?.tasks.length ? (
                  <div className="empty empty-tall"><Icon name="film" size={36} /><strong>暂无任务</strong><small>选择功能与素材后点「开始执行」</small></div>
                ) : (
                  <div className="conv-task-list">
                    {fjState.tasks.map((t) => (
                      <div className="conv-task" key={t.id} data-checked={fjChecked.includes(t.id)}>
                        <div className="conv-task-head">
                          <input type="checkbox" aria-label="勾选任务" checked={fjChecked.includes(t.id)}
                            onChange={() => toggleCheck(fjChecked, t.id, setFjChecked)} />
                          <span className="conv-task-title">[{t.name}] {(t.out || '').split('\\').pop() || t.id}</span>
                          <span className="task-state" data-status={t.status === 'completed' ? 'completed' : t.status === 'running' ? 'running' : 'failed'}>
                            {t.status === 'running' ? '处理中' : t.status === 'completed' ? '已完成' : '失败'}
                          </span>
                        </div>
                        <div className="bar"><i style={{ width: `${Math.min(100, Math.max(0, t.percent || 0))}%` }} /></div>
                        <div className="conv-task-meta">
                          <span>{t.step} · {Math.round(t.percent || 0)}%</span>
                          {t.count !== undefined && <span>产出 {t.count} 项</span>}
                          {t.status === 'completed' && <>
                            {(t.files?.length || 0) > 1 ? (t.files || []).map((f: string) => (
                              <button key={f} className="link-btn" onClick={() => openPath(f)}>打开 {f.split(/[\\/]/).pop()?.split('.').pop()?.toUpperCase()}</button>
                            )) : <button className="link-btn" onClick={() => openPath(t.out)}>打开结果</button>}
                            <button className="link-btn" onClick={() => openPath(t.out, true)}>所在文件夹</button>
                          </>}
                        </div>
                        {!!t.items?.length && <div style={{ display: 'grid', gap: 6, marginTop: 8 }}>
                          {t.items.map((it) => (
                            <div key={it.id} style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '6px 9px',
                              border: '1px solid var(--line)', borderRadius: 8, background: 'var(--control-bg)', fontSize: 12 }}>
                              <strong style={{ flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={it.name}>{it.name}</strong>
                              <span style={{ color: 'var(--muted)', flex: 'none' }}>{it.orientation} · {formatDuration(Math.round(it.duration))}</span>
                              <span style={{ color: it.verdict === '可以发' ? 'var(--ok, #16803c)' : 'var(--warn, #d97706)', fontWeight: 700, flex: 'none' }}
                                title={(it.reasons || []).join('；')}>{it.verdict === '可以发' ? '✓ 可以发' : `要你看 ${(it.reasons || []).length}`}</span>
                            </div>
                          ))}
                        </div>}
                        {t.error && <div className="conv-task-err">{t.error}</div>}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </section>
          </>
        )}

        {page === 'monitor' && (
          <>
            <section className="hero hero-compact">
              <h1>找对标 · 拆内容 · 找机会</h1>
              <p className="hero-sub">粘贴抖音账号主页链接即可同步账号与近期作品，无需扫码登录；再一键拆解钩子、观点、内容结构、受众与爆点，并生成可迁移的观点与表达方向。</p>
            </section>
            <BenchPanel />

            <section className="card">
              <div className="card-head"><h2>找对标</h2><span>添加账号主页链接 → 自动同步账号与近期作品</span></div>
              <div className="card-body">
                <div className="conv-toolbar" style={{ flexWrap: 'wrap', gap: 8 }}>
                  <input className="model-select" style={{ width: 160 }} placeholder="账号备注名" title="留空则自动填入链接里的作者昵称" value={monName} onChange={(e) => setMonName(e.target.value)} />
                  <input className="url-input" style={{ flex: '1 1 300px' }} aria-label="对标账号主页链接"
                    placeholder="抖音：账号主页分享链接或主页完整链接（备注留空自动填作者昵称）" value={monUrl} onChange={(e) => setMonUrl(e.target.value)} spellCheck={false} />
                  <input className="model-select" style={{ width: 96 }} type="number" min={5} max={1440} title="采集间隔（分钟）" value={monInterval} onChange={(e) => setMonInterval(Math.max(5, Number(e.target.value) || 60))} />
                  <button className="btn" disabled={monBusy} onClick={monAdd}><Icon name="sparkle" size={15} />添加并采集</button>
                </div>
                <div className="conv-toolbar" style={{ marginTop: 12, flexWrap: 'wrap', alignItems: 'center' }}>
                  <label className="check-row" style={{ margin: 0 }}>
                    <input type="checkbox" checked={monState?.auto ?? true} onChange={(e) => api.monitorAuto(e.target.checked, monState?.intervalMin || 60).then(loadMonitor)} />
                    <span>开启定时增量采集</span>
                  </label>
                  <small style={{ color: 'var(--muted)' }}>全局周期</small>
                  <input className="model-select" style={{ width: 78 }} type="number" min={5} max={1440}
                    value={monState?.intervalMin || 60}
                    onChange={(e) => api.monitorAuto(monState?.auto ?? true, Math.max(5, Number(e.target.value) || 60)).then(loadMonitor)} />
                  <small style={{ color: 'var(--muted)' }}>分钟</small>
                  <small style={{ color: 'var(--muted)', marginLeft: 12 }}>每账号最多</small>
                  <input className="model-select" style={{ width: 78 }} type="number" min={10} max={1000}
                    title="单账号最多采集作品条数（配合增量采集可逐步拉全账号作品）" value={monLimit} onChange={(e) => setMonLimit(Math.max(10, Math.min(1000, Number(e.target.value) || 60)))} />
                  <small style={{ color: 'var(--muted)' }}>条</small>
                  <button className="btn btn-sm" style={{ marginLeft: 'auto' }} disabled={monBusy || !(monState?.accounts || []).some((a) => a.platform === 'douyin')} onClick={() => monCollect('')}>
                    <Icon name="history" size={14} />立即采集全部
                  </button>
                </div>
                {monProgress && (monProgress.running || monProgress.phase === 'done') && (
                  <div style={{ marginTop: 12, padding: '10px 12px', border: '1px solid var(--line)', borderRadius: 10, background: 'var(--control-bg)' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8, marginBottom: 6, fontSize: 12 }}>
                      <strong>{monProgress.running ? `采集中 · ${monProgress.account || '准备中'}` : '采集完成'}</strong>
                      <span style={{ color: 'var(--muted)' }}>{monProgress.detail || `已发现 ${monProgress.found} 条 · 新增 ${monProgress.added} 条`}</span>
                    </div>
                    <div style={{ height: 8, borderRadius: 6, background: 'var(--line)', overflow: 'hidden' }}>
                      <div style={{ height: '100%', width: `${monProgress.percent || (monProgress.running ? 12 : 100)}%`,
                        background: 'var(--accent)', transition: 'width .3s ease' }} />
                    </div>
                    <div style={{ marginTop: 5, fontSize: 11, color: 'var(--muted)' }}>
                      进度 {monProgress.current}/{monProgress.total || 1} 个账号 · 已发现 {monProgress.found} 条 · 新增 {monProgress.added} 条
                    </div>
                  </div>
                )}
              </div>
            </section>

            <section className="card" style={{ marginTop: 16 }}>
              <div className="card-head"><h2>对标账号</h2><div className="head-ops">
                <span>{monState?.accounts.length || 0} 个 · 已采集 {monState?.itemCount || 0} 条{monState?.legacyCount ? ` · ${monState.legacyCount} 个旧平台已停用` : ''}</span>
                {!!monState?.legacyCount && <button className="btn btn-ghost btn-sm" onClick={async () => {
                  const old = (monState.accounts || []).filter((a) => a.platform !== 'douyin' && a.platform !== 'xhs')
                  for (const a of old) await api.monitorDelete(a.id)
                  await loadMonitor(); setToast(`已清理 ${old.length} 个旧平台订阅`)
                }}>清理旧平台订阅</button>}
              </div></div>
              <div className="card-body">
                {!monState?.accounts.length ? (
                  <div className="empty"><Icon name="search" size={36} /><strong>暂无对标账号</strong><small>在上方粘贴账号主页链接并点「添加并采集」</small></div>
                ) : (
                  <div style={{ display: 'grid', gap: 8 }}>
                    {monState.accounts.filter((a) => a.platform === 'douyin' || a.platform === 'xhs').map((a) => (
                      <div key={a.id} style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap',
                        padding: '9px 12px', border: '1px solid var(--line)', borderRadius: 10, background: 'var(--control-bg)' }}>
                        <strong style={{ minWidth: 120 }}>{a.name || '待采集后自动备注'}</strong>
                        <span className="tag" style={{ padding: '2px 7px', borderRadius: 6, background: 'var(--accent-soft)', fontSize: 11 }}>
                          {monState.platforms.find((p) => p.id === a.platform)?.label || a.platform}
                        </span>
                        <small style={{ flex: '1 1 220px', color: 'var(--muted)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={a.url}>{a.url}</small>
                        <small style={{ color: 'var(--muted)' }}>每 {a.intervalMin} 分{a.lastCheck ? ` · 上次 +${a.lastNew || 0} 条` : ' · 待首次采集'}</small>
                        {a.lastError && <small style={{ color: 'var(--warn, #d97706)' }} title={a.lastError}>采集提示：{a.lastError.slice(0, 50)}</small>}
                        <button className="btn btn-sm" disabled={monBusy} onClick={() => monCollect(a.id)}>采集</button>
                        <button className="btn btn-ghost btn-sm" onClick={() => api.monitorToggle(a.id, !a.enabled).then(loadMonitor)}>{a.enabled ? '暂停' : '启用'}</button>
                        <button className="btn btn-danger btn-sm" onClick={() => api.monitorDelete(a.id).then(() => { loadMonitor(); setToast('已删除该账号') })}><Icon name="trash" size={13} />删除</button>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </section>

            <section className="card" style={{ marginTop: 16 }}>
              <div className="card-head"><h2>近期作品</h2><span>{visibleMonItems.length} 条 · 勾选后可拆解 / 找机会 / 批量下载</span></div>
              <div className="card-body">
                {!!monState?.items.length && (
                  <div style={{ display: 'flex', gap: 8, marginBottom: 10, flexWrap: 'wrap' }}>
                    {['', ...Array.from(new Set((monState.items || []).map((x) => x.accountName || '未备注')))].map((name) => {
                      const n = name === '' ? monState.items.length : monState.items.filter((x) => (x.accountName || '未备注') === name).length
                      return (
                        <button key={name || 'all'} className={monAcct === name ? 'btn btn-sm' : 'btn btn-ghost btn-sm'}
                          onClick={() => setMonAcct(name)}>
                          {name === '' ? '全部账号' : name} · {n} 条
                        </button>
                      )
                    })}
                  </div>
                )}
                {!!visibleMonItems.length && (
                  <div className="batch-bar" style={{ marginBottom: 10, flexWrap: 'wrap' }}>
                    <input type="checkbox" aria-label="全选采集结果"
                      checked={visibleMonItems.length > 0 && visibleMonItems.every((x) => monChecked.includes(x.key))}
                      onChange={(e) => setMonChecked(e.target.checked ? visibleMonItems.map((x) => x.key) : [])} />
                    <strong>已选 {monChecked.length} 项</strong>
                    <button className="btn btn-sm" disabled={monAnalyzing || !monChecked.length} onClick={monDeconstruct}><Icon name="search" size={13} />拆解选中</button>
                    <button className="btn btn-sm" title="逐条提取选中作品的口播文案，并归档到「文案整理」" disabled={monBusy || !monChecked.length} onClick={async () => {
                      const sel = visibleMonItems.filter((x) => monChecked.includes(x.key))
                      if (!sel.length) return
                      setMonBusy(true); setError('')
                      let ok = 0
                      const errs: string[] = []
                      for (let i = 0; i < sel.length; i++) {
                        const x = sel[i]
                        setToast(`提取文案中 ${i + 1} / ${sel.length}…`)
                        try {
                          if (!x.text) await monCaptionCore(x)
                          else await scAddFromText(x.text, x.title, x.url, x.platform)
                          ok++
                        } catch (e) { errs.push(`${(x.title || x.url).slice(0, 24)}：${(e as Error).message || '提取失败'}`) }
                      }
                      try { await loadMonitor() } catch { /* 忽略 */ }
                      setMonBusy(false)
                      if (ok) setToast(`已提取并归档 ${ok} / ${sel.length} 条文案到「文案整理」`)
                      if (errs.length) fail(`${errs.length} 条失败：${errs[0]}${errs.length > 1 ? ` 等 ${errs.length} 条` : ''}`)
                    }}><Icon name="text" size={13} />提取文案并归档</button>
                    <button className="btn btn-sm" title="逐条解析选中作品并加入下载队列（保存到本地）" disabled={monBusy || !monChecked.length} onClick={async () => {
                      const sel = visibleMonItems.filter((x) => monChecked.includes(x.key))
                      if (!sel.length) return
                      setMonBusy(true); setError('')
                      let ok = 0
                      const errs: string[] = []
                      for (let i = 0; i < sel.length; i++) {
                        setToast(`批量下载中 ${i + 1} / ${sel.length}…`)
                        try {
                          const r = await api.parse(sel[i].url)
                          const idx = dedupeFormatIndices(r.formats || [])[0] ?? 0
                          const f = r.formats?.[idx]
                          if (!f) throw new Error('未解析到可用画质')
                          await api.download({
                            url: r.webpageUrl || sel[i].url, title: r.title || sel[i].title,
                            formatId: f.id, directUrl: f.directUrl || '', label: f.label,
                            kind: r.kind, images: r.images, cover: r.cover || sel[i].cover,
                            platform: r.platform || sel[i].platform,
                          })
                          ok++
                        } catch (e) { errs.push(`${(sel[i].title || sel[i].url).slice(0, 24)}：${(e as Error).message || '解析失败'}`) }
                      }
                      try { setTasks((await api.tasks()).tasks || []) } catch { /* 忽略 */ }
                      setMonBusy(false)
                      if (ok) setToast(`已加入 ${ok} / ${sel.length} 个下载任务，可在「首页」查看进度`)
                      if (errs.length) fail(`批量下载 ${sel.length - ok} 条失败：${errs[0]}${errs.length > 1 ? ` 等 ${errs.length} 条` : ''}`)
                    }}><Icon name="folder" size={13} />批量下载</button>
                    <button className="btn btn-danger btn-sm" disabled={!monChecked.length} onClick={async () => {
                      await api.monitorDeleteItems(monChecked)
                      setMonChecked([]); await loadMonitor(); setToast('已删除选中采集记录')
                    }}>删除选中</button>
                    <button className="link-btn" onClick={() => setMonChecked([])}>取消选择</button>
                    <button className="btn btn-danger btn-sm"
                      title="清空全部采集结果并重置增量游标，下次采集将重新发现主页作品"
                      onClick={async () => {
                        try {
                          const r = await api.monitorClearItems()
                          setMonChecked([])
                          await loadMonitor()
                          setToast(`已清空 ${r.removed} 条采集记录`)
                        } catch (e) { fail((e as Error).message || '清空失败') }
                      }}>清空采集记录</button>
                  </div>
                )}
                {!visibleMonItems.length ? (
                  <div className="empty empty-tall"><Icon name="channels" size={36} /><strong>{globalPlat === '全部' ? '暂无作品' : `「${globalPlat}」暂无采集作品`}</strong><small>{globalPlat === '全部' ? '添加账号后会自动采集近期作品，也可点账号后的「采集」' : '可在上方平台栏切换「全部」查看其他平台'}</small></div>
                ) : (
                  <div className="wx-rec-grid">
                    {visibleMonItems.map((x) => (
                      <div className="wx-rec-card" key={x.key} data-checked={monChecked.includes(x.key)}>
                        <input type="checkbox" className="wx-rec-check" aria-label="勾选采集作品" checked={monChecked.includes(x.key)}
                          onChange={() => toggleCheck(monChecked, x.key, setMonChecked)} />
                        <CoverImg src={x.cover} className="wx-rec-cover" phClass="wx-rec-cover wx-rec-cover-ph" iconSize={22} />
                        <div className="wx-rec-body">
                          <div className="wx-rec-title" title={x.title}>{x.title || x.url}</div>
                          <div className="wx-rec-sub">{platformLabel(x.platform)} · {x.accountName}{x.published ? ` · ${x.published}` : ''}{x.likeCount ? ` · 赞 ${x.likeCount}` : ''}{x.commentCount ? ` · 评 ${x.commentCount}` : ''}{x.collectCount ? ` · 藏 ${x.collectCount}` : ''}{x.shareCount ? ` · 转 ${x.shareCount}` : ''}{x.quality ? ` · ${x.quality}` : ''}{x.resolution ? ` (${x.resolution})` : ''}{x.duration ? ` · ${formatDuration(x.duration)}` : ''}{x.isNew ? ' · 新增' : ''}</div>
                          {x.text && <div className="caption-preview" title={x.text}>{x.text.slice(0, 80)}</div>}
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </section>

            <section className="card" style={{ marginTop: 16 }}>
              <div className="card-head"><h2>拆解与找机会</h2><span>钩子 · 观点 · 结构 · 受众 · 爆点 · 可迁移选题角度</span></div>
              <div className="card-body">
                <textarea rows={2} className="model-select decon-input" style={{ width: '100%', resize: 'vertical' }}
                  placeholder="粘贴一段文案，点右侧按钮单独拆解 / 找机会；留空则处理勾选的作品（未勾选默认最近 20 条采集作品）" value={monDeconText} onChange={(e) => setMonDeconText(e.target.value)} />
                <div className="conv-toolbar" style={{ marginTop: 8, flexWrap: 'wrap', alignItems: 'center', gap: 8 }}>
                  <small style={{ color: 'var(--muted)' }}>
                    {monDeconText.trim() ? '将拆解上方粘贴的文案' : monChecked.length ? `将处理已勾选 ${monChecked.length} 条作品` : '未勾选作品时默认处理最近 20 条采集作品'}
                  </small>
                  <div style={{ marginLeft: 'auto', display: 'flex', gap: 8 }}>
                    <button className="btn btn-sm" disabled={monAnalyzing} onClick={monDeconstruct}>
                      <Icon name="search" size={14} />{monAnalyzing ? '拆解中…' : '开始拆解'}
                    </button>
                    <button className="btn btn-sm" disabled={monAnalyzing} onClick={monFindOpportunity}>
                      <Icon name="sparkle" size={14} />找机会
                    </button>
                  </div>
                </div>
                {monDecon && (
                  <div style={{ marginTop: 12, display: 'grid', gap: 10 }}>
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center' }}>
                      <strong style={{ fontSize: 12 }}>拆解结果</strong>
                      <span className="tag" style={{ padding: '2px 8px', borderRadius: 6, background: 'var(--accent-soft)', color: 'var(--accent)', fontSize: 11 }}>已拆解 {monDecon.count} 条</span>
                      {monDecon.summary.hookTypes.map((h) => (
                        <span key={h.type} className="tag" style={{ padding: '2px 8px', borderRadius: 6, border: '1px solid var(--line)', fontSize: 11 }}>{h.type} × {h.count}</span>
                      ))}
                      {monDecon.summary.topKeywords.slice(0, 6).map((k) => (
                        <span key={k} className="tag" style={{ padding: '2px 8px', borderRadius: 6, background: 'var(--control-bg)', fontSize: 11 }}>#{k}</span>
                      ))}
                    </div>
                    {monDecon.summary.textMissingCount > 0 && <small style={{ color: 'var(--warn, #d97706)' }}>其中 {monDecon.summary.textMissingCount} 条尚未提取口播文案，已按标题拆解；在作品卡片点「提取文案并归档」后再拆解会更准确。</small>}
                    {monDecon.items.map((it) => (
                      <div key={it.key} style={{ padding: '8px 12px', border: '1px solid var(--line)', borderRadius: 10, background: 'var(--control-bg)', display: 'grid', gap: 3 }}>
                        <strong style={{ fontSize: 12.5 }}>{it.title || it.key} <span style={{ color: 'var(--muted)', fontWeight: 400 }}>· {it.hook.type}</span></strong>
                        <div style={{ fontSize: 12, lineHeight: 1.65 }}><span style={{ color: 'var(--muted)' }}>钩子：</span>{it.hook.text || '—'} <span style={{ color: 'var(--muted)' }}>｜观点：</span>{it.viewpoints.length ? it.viewpoints.join('；') : '—'}</div>
                        <div style={{ fontSize: 12, lineHeight: 1.65 }}><span style={{ color: 'var(--muted)' }}>结构：</span>{it.structure.pattern || '—'} <span style={{ color: 'var(--muted)' }}>｜受众：</span>{it.audience.label} <span style={{ color: 'var(--muted)' }}>｜爆点：</span>{it.hotspots.length ? it.hotspots.join(' / ') : '—'}</div>
                      </div>
                    ))}
                  </div>
                )}
                {monOpp && (
                  <div style={{ marginTop: 12, display: 'grid', gap: 10 }}>
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center' }}>
                      <strong style={{ fontSize: 12 }}>机会清单</strong>
                      {!!monOpp.topics.length && monOpp.topics.map((t) => (
                        <span key={t.title} className="tag" style={{ padding: '2px 8px', borderRadius: 6, border: '1px solid var(--line)', background: 'var(--control-bg)', fontSize: 11 }}>{t.title}</span>
                      ))}
                    </div>
                    <div style={{ display: 'grid', gap: 6 }}>
                      {monOpp.angles.map((a, i) => (
                        <div key={`${a.title}-${i}`} style={{ padding: '8px 10px', border: '1px solid var(--line)', borderRadius: 10, background: 'var(--control-bg)', fontSize: 12, lineHeight: 1.65 }}>
                          <strong>{a.title}</strong>
                          <div style={{ color: 'var(--muted)' }}>{a.reason}</div>
                        </div>
                      ))}
                    </div>
                    {!!monOpp.views.length && (
                      <div style={{ fontSize: 12, lineHeight: 1.65 }}>
                        <strong style={{ fontSize: 12 }}>可迁移观点：</strong>
                        {monOpp.views.map((v, i) => <div key={i}>「{v.view}」 <span style={{ color: 'var(--muted)' }}>→ {v.migration}</span></div>)}
                      </div>
                    )}
                    {!!monOpp.expressions.length && (
                      <div style={{ fontSize: 12, lineHeight: 1.65 }}>
                        <strong style={{ fontSize: 12 }}>表达方向：</strong>
                        {monOpp.expressions.map((e, i) => <div key={i}>{e.direction} <span style={{ color: 'var(--muted)' }}>· {e.advice}</span></div>)}
                      </div>
                    )}
                  </div>
                )}
                {!monDecon && !monOpp && (
                  <div className="empty" style={{ marginTop: 10 }}><Icon name="text" size={30} /><strong>尚未拆解</strong><small>粘贴文案或勾选作品后，点「开始拆解」/「找机会」</small></div>
                )}
              </div>
            </section>
          </>
        )}

        {page === 'scripts' && (
          <>
            <section className="hero hero-compact">
              <h1>文案整理 · 自动行业分类与深度二创</h1>
              <p className="hero-sub">不预设行业与话术：自动提炼关键词、按内容归纳行业分类（支持自定义分类与关键词），再用 8 套叙事框架 + 视角 / 语气 / 时长 / 原创强度做结构拆解与深度改写。</p>
            </section>
            <section className="card">
              <div className="card-head"><h2>收录文案</h2><div className="head-ops">
                <span>共 {scState?.total || 0} 条</span>
                <button className="btn btn-ghost btn-sm" disabled={scBusy || !scState?.total} onClick={async () => {
                  setScBusy(true)
                  try { const r = await api.scriptsReclassify(); await loadScripts(); setToast(`已重新归类 ${r.total} 条，变更 ${r.changed} 条`) }
                  catch (e) { fail((e as Error).message || '重新归类失败') }
                  finally { setScBusy(false) }
                }}>自动重新归类</button>
              </div></div>
              <div className="card-body">
                <textarea rows={3} className={`model-select sc-input${scNewText ? '' : ' is-empty'}`}
                  placeholder="粘贴任意行业口播文案，系统将自动提炼关键词并归入对应行业…" value={scNewText} onChange={(e) => setScNewText(e.target.value)} />
                <div className="conv-toolbar" style={{ marginTop: 8, flexWrap: 'wrap' }}>
                  <select className="model-select" style={{ width: 170 }} value={scNewCategory} onChange={(e) => setScNewCategory(e.target.value)}>
                    <option value="">自动分类（按内容提炼）</option>
                    {(scState?.categories || []).map((c) => <option key={c} value={c}>{c}</option>)}
                  </select>
                  <button className="btn" disabled={scBusy || !scNewText.trim()} onClick={async () => {
                    setScBusy(true)
                    try { await scAddFromText(scNewText.trim(), '', '手动收录', ''); setScNewText('') }
                    finally { setScBusy(false) }
                  }}>加入整理库</button>
                  <span style={{ flex: 1 }} />
                  <input className="model-select" style={{ width: 130 }} placeholder="自定义分类名" id="sc-new-cat" />
                  <input className="model-select" style={{ width: 200 }} placeholder="匹配关键词（逗号隔开，选填）" id="sc-new-cat-kw" />
                  <button className="btn btn-ghost btn-sm" onClick={async () => {
                    const el = document.getElementById('sc-new-cat') as HTMLInputElement | null
                    const kwEl = document.getElementById('sc-new-cat-kw') as HTMLInputElement | null
                    const name = el?.value?.trim() || ''
                    if (!name) { setToast('请输入分类名'); return }
                    try { await api.scriptsAddCategory(name, kwEl?.value?.trim() || ''); if (el) el.value = ''; if (kwEl) kwEl.value = ''; await loadScripts(); setToast(`已新增分类「${name}」`) }
                    catch (e) { fail((e as Error).message || '新增分类失败') }
                  }}>新增分类</button>
                </div>
                <div className="conv-toolbar" style={{ marginTop: 12, flexWrap: 'wrap' }}>
                  {['全部', ...(scState?.categories || []).filter((c) => c === '未分类' || (scState?.counts?.[c] || 0) > 0)].map((c) => (
                    <button key={c} type="button" className={`btn btn-sm ${scCategory === c ? '' : 'btn-ghost'}`}
                      onClick={() => { setScCategory(c); setScChecked([]) }}>
                      {c}{scState?.counts?.[c] ? ` (${scState.counts[c]})` : ''}
                    </button>
                  ))}
                  <input className="model-select" style={{ width: 180, marginLeft: 'auto' }} placeholder="搜索关键词…" value={scKeyword} onChange={(e) => setScKeyword(e.target.value)} />
                </div>
              </div>
            </section>

            <section className="card" style={{ marginTop: 16 }}>
              <div className="card-head">
                <h2>分类文案库</h2>
                <div className="head-ops">
                  <span>{visibleScriptItems.length} 条</span>
                  <button className="btn btn-ghost btn-sm" disabled={!visibleScriptItems.length}
                    onClick={() => setScCollapsed(visibleScriptItems.map((x) => x.id))}>全部折叠</button>
                  <button className="btn btn-ghost btn-sm" disabled={!scCollapsed.length}
                    onClick={() => setScCollapsed([])}>全部展开</button>
                  <button className="btn btn-ghost btn-sm" disabled={!visibleScriptItems.length} onClick={async () => {
                    const r = await api.scriptsExport(visibleScriptItems.map((x) => x.id), 'docx'); setToast(`已导出 ${r.count} 条 Word`); openPath(r.file)
                  }}>导出 Word</button>
                  <button className="btn btn-ghost btn-sm" disabled={!visibleScriptItems.length} onClick={async () => {
                    const r = await api.scriptsExport(visibleScriptItems.map((x) => x.id), 'md'); setToast(`已导出 ${r.count} 条`); openPath(r.file)
                  }}>导出全部 MD</button>
                  <button className="btn btn-ghost btn-sm" disabled={!visibleScriptItems.length} onClick={async () => {
                    const r = await api.scriptsExport(visibleScriptItems.map((x) => x.id), 'csv'); setToast(`已导出 ${r.count} 条`); openPath(r.file)
                  }}>导出 CSV</button>
                </div>
              </div>
              <div className="card-body">
                {!!visibleScriptItems.length && (
                  <div className="batch-bar" style={{ marginBottom: 10 }}>
                    <input type="checkbox" aria-label="全选文案"
                      checked={visibleScriptItems.length > 0 && visibleScriptItems.every((x) => scChecked.includes(x.id))}
                      onChange={(e) => setScChecked(e.target.checked ? visibleScriptItems.map((x) => x.id) : [])} />
                    <strong>已选 {scChecked.length} 项</strong>
                    <button className="btn btn-sm" disabled={scChecked.length < 1} onClick={async () => {
                      setScBusy(true)
                      try {
                        const r = await api.scriptsCompose({ ids: scChecked, style: '深度重构', options: { ...scOpt, targetSec: Number(scOpt.targetSec), creativity: Number(scOpt.creativity) } })
                        setScDraft(r.text)
                        if (r.analysis) setScAnalysis(r.analysis as typeof scAnalysis)
                        setToast(`已按结构整理 ${r.count} 条，生成二创草稿（${r.engine}）`)
                      } catch (e) { fail((e as Error).message || '组合成稿失败') }
                      finally { setScBusy(false) }
                    }}>组合成稿 · 二次创作</button>
                    <button className="btn btn-ghost btn-sm" disabled={!scChecked.length} onClick={async () => {
                      const r = await api.scriptsExport(scChecked, 'md'); setToast(`已导出选中 ${r.count} 条`); openPath(r.file)
                    }}>导出选中</button>
                    <button className="btn btn-danger btn-sm" disabled={!scChecked.length} onClick={async () => {
                      await api.scriptsDelete(scChecked); setScChecked([]); await loadScripts(); setToast('已删除选中文案')
                    }}>删除选中</button>
                    <button className="link-btn" onClick={() => setScChecked([])}>取消选择</button>
                  </div>
                )}
                {!visibleScriptItems.length ? (
                  <div className="empty empty-tall"><Icon name="text" size={36} /><strong>{globalPlat === '全部' ? '还没有归档文案' : `「${globalPlat}」暂无归档文案`}</strong><small>{globalPlat === '全部' ? '在「口播拆解表」点「加入文案整理」，或直接粘贴文案' : '可在上方平台栏切换「全部」查看其他平台'}</small></div>
                ) : (
                  <div style={{ display: 'grid', gap: 8 }}>
                    {visibleScriptItems.map((x) => {
                      const collapsed = scCollapsed.includes(x.id)
                      return (
                      <div key={x.id} className="sc-item" data-checked={scChecked.includes(x.id)}
                        style={{ padding: '10px 12px', border: '1px solid var(--line)', borderRadius: 10, background: scChecked.includes(x.id) ? 'var(--accent-soft)' : 'var(--control-bg)' }}>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginBottom: collapsed ? 0 : 6 }}>
                          <input type="checkbox" aria-label={`勾选文案 ${x.id}`} checked={scChecked.includes(x.id)}
                            onChange={() => toggleCheck(scChecked, x.id, setScChecked)} />
                          <select className="model-select" style={{ width: 120, padding: '3px 6px', fontSize: 12 }}
                            value={x.category} onChange={(e) => api.scriptsUpdate({ id: x.id, category: e.target.value }).then(loadScripts)}>
                            {(scState?.categories || []).map((c) => <option key={c} value={c}>{c}</option>)}
                          </select>
                          {x.structure && <span className="tag" style={{ padding: '2px 7px', borderRadius: 6, background: 'var(--accent-soft)', fontSize: 11 }}>{x.structure}</span>}
                          <strong style={{ flex: 1, minWidth: 120 }}>{x.title || '口播文案'}</strong>
                          <small style={{ color: 'var(--muted)' }}>{new Date(x.at).toLocaleString('zh-CN')}</small>
                          <button className="link-btn" onClick={() => toggleCheck(scCollapsed, x.id, setScCollapsed)}>{collapsed ? '展开' : '折叠'}</button>
                          <button className="link-btn" onClick={async () => {
                            const r = await api.scriptsRewrite({ text: x.text, style: '深度重构', options: { ...scOpt, targetSec: Number(scOpt.targetSec), creativity: Number(scOpt.creativity) } })
                            await api.scriptsUpdate({ id: x.id, rewrite: r.text })
                            setScDraft(r.text)
                            if (r.analysis) setScAnalysis(r.analysis as typeof scAnalysis)
                            await loadScripts()
                            setToast(`二创完成（${r.engine}）`)
                          }}>单条深度改写</button>
                          <button className="link-btn" onClick={() => openPath(x.source)}>来源</button>
                        </div>
                        {!collapsed && (
                          <>
                            {!!x.keywords?.length && <div style={{ fontSize: 11, color: 'var(--muted)', marginBottom: 4 }}>关键词：{x.keywords.slice(0, 6).join(' · ')}</div>}
                            <div style={{ whiteSpace: 'pre-wrap', fontSize: 13, maxHeight: 220, overflow: 'auto', lineHeight: 1.7 }}>{x.text}</div>
                            {x.rewrite && <details style={{ marginTop: 6 }}><summary style={{ cursor: 'pointer', fontSize: 12, color: 'var(--muted)' }}>查看二创稿</summary>
                              <div style={{ whiteSpace: 'pre-wrap', fontSize: 13, marginTop: 6, lineHeight: 1.7 }}>{x.rewrite}</div></details>}
                          </>
                        )}
                      </div>
                      )
                    })}
                  </div>
                )}
              </div>
            </section>

            <section className="card draft-studio" style={{ marginTop: 16 }}>
              <div className="card-head"><h2>二次创作台 · 深度结构调整</h2><span>框架 / 视角 / 语气 / 时长 / 原创强度 / 备选钩子 · 精排预览 · 导出 Word</span></div>
              <div className="card-body">
                <div className="conv-toolbar" style={{ marginBottom: 8, flexWrap: 'wrap' }}>
                  <select className="model-select" style={{ width: 190 }} value={scOpt.framework} onChange={(e) => setScOpt({ ...scOpt, framework: e.target.value })} title="叙事框架">
                    <option value="auto">框架：智能匹配</option>
                    <option value="PAS">PAS · 痛点/放大/方案</option>
                    <option value="AIDA">AIDA · 注意/兴趣/行动</option>
                    <option value="SCQA">SCQA · 情境/冲突/答案</option>
                    <option value="问题解决">现象/原因/方法/结果</option>
                    <option value="故事反差">铺垫/转折/真相/启示</option>
                    <option value="清单干货">结论/要点/案例/总结</option>
                    <option value="对比测评">维度/对比/结论/建议</option>
                    <option value="观点评论">立场/论据/反方/结论</option>
                  </select>
                  <select className="model-select" style={{ width: 130 }} value={scOpt.persona} onChange={(e) => setScOpt({ ...scOpt, persona: e.target.value })} title="叙事视角">
                    <option value="first">第一人称</option><option value="third">第三人称</option><option value="neutral">客观解说</option>
                  </select>
                  <select className="model-select" style={{ width: 130 }} value={scOpt.tone} onChange={(e) => setScOpt({ ...scOpt, tone: e.target.value })} title="语气">
                    <option value="natural">自然口语</option><option value="professional">克制专业</option><option value="sharp">犀利直给</option><option value="warm">温和共情</option>
                  </select>
                  <select className="model-select" style={{ width: 126 }} value={scOpt.targetSec} onChange={(e) => setScOpt({ ...scOpt, targetSec: e.target.value })} title="目标口播时长（约 4 字/秒）">
                    <option value="0">不限时长</option><option value="15">约 15 秒</option><option value="30">约 30 秒</option><option value="60">约 60 秒</option><option value="90">约 90 秒</option>
                  </select>
                  <select className="model-select" style={{ width: 126 }} value={scOpt.creativity} onChange={(e) => setScOpt({ ...scOpt, creativity: e.target.value })} title="原创强度">
                    <option value="1">1 · 保守微调</option><option value="2">2 · 中度重构</option><option value="3">3 · 深度改写</option>
                  </select>
                  <label className="check-row" style={{ margin: 0 }}><input type="checkbox" checked={scOpt.keepCta} onChange={(e) => setScOpt({ ...scOpt, keepCta: e.target.checked })} /><span>保留收尾引导</span></label>
                  <button className="btn btn-sm" style={{ marginLeft: 'auto' }} disabled={scBusy || (!scChecked.length && !scDraft.trim() && !scNewText.trim())} onClick={async () => {
                    const source = scChecked.length
                      ? (scState?.items || []).filter((x) => scChecked.includes(x.id)).map((x) => x.text).join('\n\n')
                      : (scNewText.trim() || scDraft.trim())
                    if (!source) { fail('请先勾选文案，或粘贴 / 生成一稿后再重新解构'); return }
                    setScBusy(true)
                    try {
                      const a = await api.scriptsAnalyze(source)
                      setScAnalysis(a)
                      const r = await api.scriptsRewrite({
                        text: source, style: '深度重构',
                        options: { ...scOpt, targetSec: Number(scOpt.targetSec), creativity: Number(scOpt.creativity) },
                      })
                      setScDraft(r.text)
                      if (r.analysis) setScAnalysis(r.analysis as typeof scAnalysis)
                      setScDraftEdit(false)
                      setToast(`已重新解构并输出（${r.engine || '离线引擎'}）`)
                    } catch (e) { fail((e as Error).message || '重新解构失败') }
                    finally { setScBusy(false) }
                  }}>重新解构后重新输出</button>
                </div>
                <div className="conv-toolbar" style={{ marginBottom: 10, flexWrap: 'wrap' }}>
                  <input className="model-select" style={{ width: 170 }} placeholder="行业 / 主题（选填）" value={scOpt.industry} onChange={(e) => setScOpt({ ...scOpt, industry: e.target.value })} />
                  <input className="model-select" style={{ width: 170 }} placeholder="目标受众（选填）" value={scOpt.audience} onChange={(e) => setScOpt({ ...scOpt, audience: e.target.value })} />
                  <button className="btn btn-ghost btn-sm" disabled={scBusy || !scNewText.trim()} onClick={async () => {
                    setScBusy(true)
                    try { const r = await api.scriptsAnalyze(scNewText.trim()); setScAnalysis(r); setToast(`已拆解 ${r.sentenceCount} 句，约 ${r.estimatedSeconds} 秒`) }
                    catch (e) { fail((e as Error).message || '拆解失败') }
                    finally { setScBusy(false) }
                  }}>一键拆解上方文案</button>
                  <button className="btn btn-ghost btn-sm" disabled={!scChecked.length || scBusy} onClick={async () => {
                    setScBusy(true)
                    try {
                      const r = await api.scriptsCompose({ ids: scChecked, style: '深度重构', options: { ...scOpt, targetSec: Number(scOpt.targetSec), creativity: Number(scOpt.creativity) } })
                      setScDraft(r.text); if (r.analysis) setScAnalysis(r.analysis as typeof scAnalysis)
                      setToast(`已生成二创草稿（${r.engine}）`)
                    } catch (e) { fail((e as Error).message || '生成失败') }
                    finally { setScBusy(false) }
                  }}>按已选生成</button>
                  <button className="btn btn-ghost btn-sm" disabled={!scDraft} onClick={() => navigator.clipboard?.writeText(scDraft).then(() => setToast('二创稿已复制'))}>复制草稿</button>
                  <button className="btn btn-ghost btn-sm" disabled={!scDraft} onClick={() => setScDraftEdit((v) => !v)}>{scDraftEdit ? '精排预览' : '编辑草稿'}</button>
                  <button className="btn btn-sm" disabled={!scDraft} onClick={exportDraftWord}>导出 Word</button>
                  <button className="btn btn-sm" disabled={!scDraft || !scChecked.length} onClick={async () => {
                    await api.scriptsUpdate({ id: scChecked[0], rewrite: scDraft })
                    await loadScripts(); setToast('已保存到首条选中文案的二创稿')
                  }}>保存到文案</button>
                </div>
                {scAnalysis && (
                  <div style={{ padding: '8px 10px', marginBottom: 10, borderRadius: 8, background: 'var(--accent-soft)', fontSize: 12 }}>
                    <strong>结构拆解</strong>：{Object.entries(scAnalysis.roleCounts || {}).map(([k, v]) => `${k} ${v}`).join(' / ') || '待分析'}
                    {' · '}预计 {scAnalysis.estimatedSeconds} 秒 · 关键词：{(scAnalysis.keywords || []).slice(0, 6).join(' / ') || '无'}
                  </div>
                )}
                {!scDraftEdit ? (
                  scDraft ? (
                    <div className="draft-paper">
                      {parseDraftBlocks(scDraft).map((b, i) => b.type === 'section' ? (
                        <div className="draft-sec" key={i}>
                          <div className="draft-sec-title">【{b.title}】{b.text && <span className="draft-sec-rest">{b.text}</span>}</div>
                          {b.title === '核心关键词' && b.text && (
                            <div className="draft-chips">{b.text.split(/[\/、,，]/).map((k) => k.trim()).filter(Boolean).map((k, j) => <span className="draft-chip" key={j}>{k}</span>)}</div>
                          )}
                        </div>
                      ) : b.type === 'item' ? (
                        <div className="draft-item" key={i}>{b.text}</div>
                      ) : (
                        <p className="draft-p" key={i}>{b.text}</p>
                      ))}
                    </div>
                  ) : (
                    <div className="draft-paper draft-placeholder">勾选文案后点「按已选生成」，二创稿会在此按结构精排展示，并可一键导出 Word。</div>
                  )
                ) : (
                  <textarea rows={18} className="model-select draft-editor" style={{ width: '100%', resize: 'vertical', lineHeight: 1.8 }}
                    placeholder="勾选文案后点「按已选生成」，或在此直接编辑口播脚本…" value={scDraft} onChange={(e) => setScDraft(e.target.value)} />
                )}
              </div>
            </section>
          </>
        )}

      </main>
      <footer className="app-foot">Powered by Journey · v{health.v || '4.0.7'}</footer>
      </div>

      {parsing && (
        <div className="progress-dock" role="status">
          <div className="progress-info">
            <Icon name="history" size={15} />
            <span>{stage || '正在提交链接…'}</span>
            <span className="progress-num">{Math.round(prog)}%</span>
          </div>
          <div className="bar dock-bar"><i style={{ width: `${Math.min(100, Math.max(0, prog))}%` }} /></div>
        </div>
      )}

      {settingsOpen && (
        <div className="drawer-mask" onClick={() => setSettingsOpen(false)}>
          <aside className="drawer" onClick={(e) => e.stopPropagation()}>
            <div className="drawer-head"><h2>偏好设置</h2><button className="icon-btn" onClick={() => setSettingsOpen(false)}><Icon name="close" size={17} /></button></div>
            <div className="drawer-body">
              <div className="field">
                <label>默认保存目录</label>
                <div className="field-row">
                  <input value={dirDraft} onChange={(e) => setDirDraft(e.target.value)} spellCheck={false} />
                  <button className="btn btn-ghost btn-sm" title="选择保存文件夹" onClick={pickDefaultDir}><Icon name="folder" size={15} /></button>
                </div>
                <small>所有通过链接下载的文件均保存在此目录；视频号保存目录请在「视频号」页面独立设置。</small>
              </div>
              <div className="field">
                <label>浏览器 Cookie 来源</label>
                <select value={settings.cookieBrowser} onChange={(e) => setSettings((s) => ({ ...s, cookieBrowser: e.target.value }))}>
                  <option value="auto">自动探测（推荐）</option>
                  <option value="chrome">Chrome</option>
                  <option value="edge">Edge</option>
                  <option value="firefox">Firefox</option>
                  <option value="off">不使用</option>
                </select>
                <small>用于小红书 / 抖音 / B站 / YouTube 等需要登录态的站点，规避风控。</small>
              </div>
              <div className="field">
                <label>小红书 Cookie（推荐，最可靠）</label>
                <textarea
                  className="cookie-input"
                  rows={3}
                  placeholder="粘贴登录态 Cookie：浏览器打开小红书 → 按 F12 → Network → 刷新页面 → 点击第一个请求 → 在 Request Headers 里复制 Cookie 的整段值粘贴到这里"
                  value={xhsCookieDraft}
                  onChange={(e) => setXhsCookieDraft(e.target.value)}
                  spellCheck={false}
                />
                <div className="field-row">
                  <button className="btn btn-ghost btn-sm" disabled={cookieBusy || !xhsCookieDraft.trim()} onClick={() => saveCookie('xhs')}>
                    {cookieBusy ? '保存中…' : '保存 Cookie'}
                  </button>
                  {xhsCookieSaved && <small style={{ alignSelf: 'center' }}>已保存 · {xhsCookieSaved}</small>}
                </div>
                <small>粘贴后小红书解析/下载/口播转写直接以你的登录态进行。注意：Edge 快照解不出登录 Cookie（App-Bound 加密），手动粘贴是唯一可靠方式。Cookie 失效（几个月后）重新粘贴一次即可。</small>
              </div>
              <div className="field">
                <label>快手 Cookie（风控时使用）</label>
                <textarea
                  className="cookie-input"
                  rows={3}
                  placeholder="快手遇到风控时粘贴：浏览器打开快手并登录 → F12 → Network → 刷新 → 点第一个请求 → 复制 Request Headers 里的 Cookie 值"
                  value={kuaCookieDraft}
                  onChange={(e) => setKuaCookieDraft(e.target.value)}
                  spellCheck={false}
                />
                <div className="field-row">
                  <button className="btn btn-ghost btn-sm" disabled={cookieBusy || !kuaCookieDraft.trim()} onClick={() => saveCookie('kuaishou')}>
                    {cookieBusy ? '保存中…' : '保存 Cookie'}
                  </button>
                  {kuaCookieSaved && <small style={{ alignSelf: 'center' }}>已保存 · {kuaCookieSaved}</small>}
                </div>
                <small>快手匿名解析多数情况可用（/f/ 短链会自动展开）；如遇「解析受限」再粘贴登录态即可。</small>
              </div>
              <div className="field">
                <label>桌面图标</label>
                <div className="field-row">
                  <button className="btn btn-ghost btn-sm" onClick={async () => {
                    try {
                      const r = await api.desktopShortcut()
                      if (r.ok === false) fail(r.error || '创建桌面快捷方式失败')
                      else setToast(`桌面图标已更新：${r.lnk || '拾影 · 集流.lnk'}`)
                    } catch (e) { fail((e as Error).message || '创建桌面快捷方式失败') }
                  }}><Icon name="film" size={14} />创建 / 更新桌面图标</button>
                  <small style={{ alignSelf: 'center' }}>使用当前版本的高清蓝底胶片图标，并刷新系统图标缓存</small>
                </div>
              </div>
              <div className="field">
                <label>关于</label>
                <div className="about-box">
                  <p><strong>拾影 · 集流 4.0.4</strong></p>
                  <p>全部解析与下载在本机完成，无第三方中转服务。</p>
                </div>
              </div>
            </div>
            <div className="drawer-foot">
              <button className="btn btn-ghost btn-sm" onClick={quitApp} title="停止本地服务并退出（无窗口启动器会随之关闭）">
                <Icon name="power" size={14} />退出应用
              </button>
              <button className="btn btn-ghost btn-sm" onClick={() => setSettingsOpen(false)}>取消</button>
              <button className="btn btn-sm" onClick={saveSettings}>保存</button>
            </div>
          </aside>
        </div>
      )}

      {vtEditTask && (
        <div className="modal-mask" onClick={() => setVtEditTask(null)}>
          <div className="modal" style={{ maxWidth: 860, width: '92vw' }} onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
            <div className="modal-head"><h3>逐句核对与重烧录</h3><span>修改原文 / 译文 / 时间轴后保存，SRT 与硬字幕成片同步更新</span></div>
            <div className="modal-body" style={{ maxHeight: '62vh', overflow: 'auto' }}>
              {vtCues.map((c, i) => (
                <div key={i} style={{ border: '1px solid var(--border)', borderRadius: 8, padding: 10, marginBottom: 8 }}>
                  <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 6 }}>
                    <strong>#{i + 1}</strong>
                    <input className="model-select" style={{ width: 92 }} type="number" step={0.05} value={c.start}
                      onChange={(e) => setVtCues(vtCues.map((x, j) => j === i ? { ...x, start: Number(e.target.value) } : x))} />
                    <span>→</span>
                    <input className="model-select" style={{ width: 92 }} type="number" step={0.05} value={c.end}
                      onChange={(e) => setVtCues(vtCues.map((x, j) => j === i ? { ...x, end: Number(e.target.value) } : x))} />
                    <button className="link-btn" style={{ marginLeft: 'auto' }} onClick={() => setVtCues(vtCues.filter((_, j) => j !== i))}>删除此句</button>
                  </div>
                  <input className="model-select" style={{ width: '100%', marginBottom: 6 }} placeholder="原文" value={c.text}
                    onChange={(e) => setVtCues(vtCues.map((x, j) => j === i ? { ...x, text: e.target.value } : x))} />
                  <input className="model-select" style={{ width: '100%' }} placeholder="译文" value={c.translated || ''}
                    onChange={(e) => setVtCues(vtCues.map((x, j) => j === i ? { ...x, translated: e.target.value } : x))} />
                </div>
              ))}
            </div>
            <div className="modal-foot">
              <button className="btn btn-ghost btn-sm" disabled={vtCueBusy} onClick={() => setVtEditTask(null)}>取消</button>
              <button className="btn btn-ghost btn-sm" disabled={vtCueBusy} onClick={vtProofCues}>AI 纠错全部原文</button>
              <button className="btn btn-sm" disabled={vtCueBusy} onClick={() => vtSaveReview(false)}>仅保存字幕</button>
              <button className="btn btn-sm" disabled={vtCueBusy} onClick={() => vtSaveReview(true)}>{vtCueBusy ? '处理中…' : '保存并重烧录成片'}</button>
            </div>
          </div>
        </div>
      )}

      {clearScope && (
        <ClearModal scope={clearScope} busy={clearBusy}
          onCancel={() => setClearScope(null)} onConfirm={doClear} />
      )}
    </div>
  )
}
