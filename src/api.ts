import type { CaptionJob, ClearScope, ComponentsState, Cue, FjState, Format, HistoryItem, LibraryState, Parsed, Settings, Task, VTranslateState, VtSourceFile, WxRecord } from './model'

type Resp<T> = { ok: boolean; result?: T; error?: string }

async function request<T>(path: string, method = 'GET', body?: unknown, formData?: FormData): Promise<T> {
  const res = await fetch(path, {
    method,
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: formData || (body === undefined ? undefined : JSON.stringify(body)),
  })
  const data = (await res.json().catch(() => ({}))) as Record<string, unknown> & Resp<T>
  if (!res.ok || data.ok === false) throw new Error(data.error || `请求失败 (${res.status})`)
  return (Object.prototype.hasOwnProperty.call(data, 'result') ? data.result : data) as T
}

export const api = {
  health: () => request<{ ok: boolean; app: string; version: string; wx: boolean; ff?: boolean; ffVersion?: string }>('/api/health'),
  clipboardRead: () => request<{ ok: boolean; text: string }>('/api/clipboard/read'),
  shutdown: () => request<{ ok: boolean; message: string }>('/api/app/shutdown', 'POST'),
  parse: (url: string) => request<Parsed>('/api/parse', 'POST', { url }),
  download: (payload: { url: string; title: string; formatId: string; directUrl: string; label: string; kind?: string; images?: string[]; cover?: string; platform?: string }) =>
    request<{ task: Task }>('/api/download', 'POST', payload),
  tasks: () => request<{ tasks: Task[] }>('/api/tasks'),
  cancel: (id: string) => request<unknown>('/api/cancel', 'POST', { id }),
  settings: () => request<Settings>('/api/settings'),
  saveSettings: (patch: Partial<Settings>) => request<Settings>('/api/settings', 'POST', patch),
  wxDir: () => request<{ ok: boolean; wxDir: string }>('/api/wx/dir'),
  saveWxDir: (dir: string) => request<{ ok: boolean; wxDir: string }>('/api/wx/dir', 'POST', { dir }),
  pickWxDir: (initial = '') => request<{ ok: boolean; wxDir: string; cancelled?: boolean; error?: string }>('/api/wx/dir/pick', 'POST', { initial }),
  pickDir: (initial = '') => request<{ ok: boolean; dir: string; cancelled?: boolean; error?: string }>('/api/pick-dir', 'POST', { initial }),
  desktopShortcut: () => request<{ ok: boolean; lnk?: string; target?: string; icon?: string; error?: string }>('/api/desktop-shortcut', 'POST', {}),
  history: () => request<HistoryItem[]>('/api/history'),
  clearHistory: (scope: 'all' | 'link' | 'wx' | 'library' = 'all', deleteFiles = false) =>
    request<{ ok: boolean; removed?: number; deleted?: number }>('/api/history/clear', 'POST', { scope, deleteFiles }),
  clearTasks: (deleteFiles = false) => request<{ ok: boolean }>('/api/tasks/clear', 'POST', { deleteFiles }),
  clearWxTasks: (deleteFiles = false) => request<{ ok: boolean; removed?: number }>('/api/wx/tasks/clear', 'POST', { deleteFiles }),
  open: (file: string, folder = false) => request<unknown>('/api/open', 'POST', { path: file, folder }),
  wxStatus: () => request<{ running: boolean; consoleUrl: string; exe: string; logTail: string; hint: string }>('/api/wx/status'),
  wxStart: () => request<{ ok: boolean; running: boolean }>('/api/wx/start', 'POST'),
  wxStop: () => request<{ ok: boolean; running: boolean }>('/api/wx/stop', 'POST'),
  asrStatus: () => request<{ installed: boolean; runtimeReady: boolean; files: number; totalFiles: number; missing: string[]; totalMB: number }>('/api/asr/status'),
  asrInstall: () => request<{ installed: boolean; runtimeReady: boolean }>('/api/asr/install', 'POST'),
  captions: () => request<{ jobs: CaptionJob[] }>('/api/captions'),
  clearCaptions: (deleteFiles = true) => request<{ ok: boolean; removed?: number; deleted?: number }>('/api/captions', 'DELETE', { deleteFiles }),
  caption: (url: string, model = 'tiny', expect?: Record<string, unknown>) =>
    request<CaptionJob>('/api/caption', 'POST', { url, model, expect: expect || {} }),
  captionLocal: (file: File, model = 'tiny') => {
    const fd = new FormData()
    fd.append('file', file, file.name)
    return request<CaptionJob>(`/api/caption/local?model=${encodeURIComponent(model)}`, 'POST', undefined, fd)
  },
  cookieSnapshotInfo: () => request<{ ok: boolean; snapshots: Record<string, { updated: string }>; browser: string }>('/api/cookie-snapshot'),
  cookieSnapshot: (browser: string) => request<{ ok: boolean; browser?: string; updated?: string }>('/api/cookie-snapshot', 'POST', { browser }),
  manualCookieStatus: () => request<{ ok: boolean; cookies: Record<string, { updated: string }> }>('/api/manual-cookie'),
  saveManualCookie: (platform: string, text: string) => request<{ ok: boolean; count?: number; cleared?: boolean }>('/api/manual-cookie', 'POST', { platform, text }),
  wxRecords: () => request<{ ok: boolean; records: WxRecord[]; pairCount: number; snapDir: string }>('/api/wx/records'),
  clearWxRecords: () => request<{ ok: boolean; removed: number; pairsCleared: number; note?: string }>('/api/wx/records/clear', 'POST'),
  deleteWxRecords: (ids: string[]) => request<{ ok: boolean; removed: number; pairsCleared: number; note?: string }>('/api/wx/records/delete', 'POST', { ids }),
  wxPairsSync: () => request<{ ok: boolean; total: number; added: number; snapExists: boolean }>('/api/wx/pairs/sync', 'POST'),
  wxTasks: () => request<{ ok: boolean; tasks: Task[] }>('/api/wx/tasks'),
  wxDownload: (v: { id: string; title?: string; cover?: string; out_dir?: string }) =>
    request<{ ok: boolean; task: Task }>('/api/wx/download', 'POST', v),
  components: () => request<ComponentsState>('/api/components'),
  installComponent: (id: string) => request<ComponentsState & { already?: boolean; installed?: boolean; error?: string }>('/api/components/install', 'POST', { id }),
  library: () => request<LibraryState>('/api/library'),
  itemsDelete: (scope: 'library' | 'task' | 'fjkit' | 'caption' | 'vtranslate' | 'wxtask', ids: string[], deleteFiles = false) =>
    request<{ ok: boolean; removed?: number; deleted?: number }>('/api/items/delete', 'POST', { scope, ids, deleteFiles }),
  scriptNotes: () => request<Record<string, string>>('/api/script-notes'),
  saveScriptNote: (id: string, note: string) => request<{ ok: boolean }>('/api/script-notes/save', 'POST', { id, note }),
  vtStatus: () => request<VTranslateState>('/api/vtranslate/status'),
  vtUpload: (file: File) => {
    const fd = new FormData()
    fd.append('file', file, file.name)
    return request<{ ok: boolean; file: { name: string; path: string; size: number } }>('/api/vtranslate/upload', 'POST', undefined, fd)
  },
  vtStart: (body: Record<string, unknown>) => request<{ ok: boolean; id: string }>('/api/vtranslate/start', 'POST', body),
  vtClear: (deleteFiles = false) => request<{ ok: boolean; removed: number }>('/api/vtranslate/clear', 'POST', { deleteFiles }),
  vtSources: (dir = '') => request<{ ok: boolean; dir: string; files: VtSourceFile[] }>('/api/vtranslate/sources', 'POST', { dir }),
  vtCues: (id: string) => request<{ ok: boolean; cues: Cue[] }>('/api/vtranslate/cues?id=' + encodeURIComponent(id)),
  vtSaveCues: (id: string, cues: Cue[], reburn = true) =>
    request<{ ok: boolean; cues: number }>('/api/vtranslate/cues', 'POST', { id, cues, reburn }),
  vtGlossary: () => request<{ ok: boolean; items: Record<string, string> }>('/api/vtranslate/glossary'),
  vtSaveGlossary: (items: Record<string, string>) =>
    request<{ ok: boolean; count: number }>('/api/vtranslate/glossary', 'POST', { items }),
  vtLlm: () => request<{ ok: boolean; baseUrl?: string; apiKey?: string; model?: string }>('/api/vtranslate/llm'),
  vtSaveLlm: (cfg: Record<string, string>) =>
    request<{ ok: boolean }>('/api/vtranslate/llm', 'POST', { cfg }),
  vtProofread: (body: { text?: string; cues?: Cue[]; cfg?: Record<string, string> }) =>
    request<{ ok: boolean; text?: string; cues?: Cue[] }>('/api/vtranslate/proofread', 'POST', body),
  // 逐文件独立上传：避免一次打包几十个视频导致整批卡住无反馈；同名同大小服务端自动去重
  fjUpload: async (files: FileList | File[], onProgress?: (done: number, total: number, name: string) => void) => {
    const list = Array.from(files)
    const out: { name: string; path: string; size: number }[] = []
    for (let i = 0; i < list.length; i++) {
      const f = list[i]
      onProgress?.(i, list.length, f.name)
      const fd = new FormData()
      fd.append('files', f, f.name)
      const r = await request<{ ok: boolean; files: { name: string; path: string; size: number }[] }>(
        '/api/fjkit/upload', 'POST', undefined, fd)
      out.push(...(r.files || []))
      onProgress?.(i + 1, list.length, f.name)
    }
    return { ok: true, files: out }
  },
  fjStatus: () => request<FjState>('/api/fjkit/status'),
  fjScanDir: (dir: string) => request<{ ok: boolean; dir: string; files: { name: string; path: string; size: number }[]; count: number; error?: string }>('/api/fjkit/scan-dir', 'POST', { dir }),
  fjAnalyze: (body: { files: string[]; analyzeRatio?: number; skipBad?: boolean }) =>
    request<{ ok: boolean; count: number; files: { name: string; duration: number; orientation: string; shots: number; badSpans: number[][] }[] }>('/api/fjkit/analyze', 'POST', body),
  fjStart: (module: string, payload: Record<string, unknown>) =>
    request<{ ok: boolean; id: string }>('/api/fjkit/start', 'POST', { module, payload }),
  fjClear: (deleteFiles = false) => request<{ ok: boolean; removed: number }>('/api/fjkit/clear', 'POST', { deleteFiles }),

  monitorStatus: () => request<MonitorState>('/api/monitor/status'),
  monitorAdd: (body: { name?: string; platform?: string; url: string; intervalMin?: number }) =>
    request<{ ok: boolean; account: MonitorAccount }>('/api/monitor/account', 'POST', body),
  monitorDelete: (id: string) => request<{ ok: boolean; removed: number }>('/api/monitor/account/delete', 'POST', { id }),
  monitorToggle: (id: string, enabled: boolean) => request<{ ok: boolean }>('/api/monitor/account/toggle', 'POST', { id, enabled }),
  monitorAuto: (auto: boolean, intervalMin: number) => request<{ ok: boolean; auto: boolean; intervalMin: number }>('/api/monitor/auto', 'POST', { auto, intervalMin }),
  monitorCollect: (id = '', maxPerAccount = 60) => request<{ ok: boolean; checked: number; added: number; details: { id: string; name?: string; found?: number; added?: number; error?: string; warning?: string }[] }>('/api/monitor/collect', 'POST', { id, maxPerAccount }),
  monitorProgress: () => request<{ ok: boolean; running: boolean; phase: string; current: number; total: number; found: number; added: number; percent: number; account: string; detail: string }>('/api/monitor/progress'),
  monitorDeconstruct: (body: { keys?: string[]; text?: string; limit?: number }) =>
    request<MonitorDeconstruct>('/api/monitor/deconstruct', 'POST', body),
  monitorOpportunity: (body: { keys?: string[]; text?: string; limit?: number }) =>
    request<MonitorOpportunity>('/api/monitor/opportunity', 'POST', body),
  monitorLoginStart: (plat: 'douyin' | 'xhs') => request<{ ok: boolean; pid: number; hidden?: boolean; url: string; hint: string }>('/api/monitor/login/start', 'POST', { plat }),
  monitorLoginQr: (plat: 'douyin' | 'xhs') => request<{ ok: boolean; loggedIn?: boolean; qr?: string; hint?: string; error?: string }>('/api/monitor/login/qr', 'POST', { plat }),
  monitorLoginFinish: (plat: 'douyin' | 'xhs') => request<{ ok: boolean; loggedIn?: boolean; keys?: string[]; hint?: string; error?: string }>('/api/monitor/login/finish', 'POST', { plat }),
  monitorLoginStatus: () => request<{ ok: boolean; login: Record<string, { loggedIn: boolean; keys: string[]; cookieLen: number }> }>('/api/monitor/login/status'),
  monitorLoginClose: () => request<{ ok: boolean }>('/api/monitor/login/close', 'POST', {}),
  openUrl: (url: string) => request<{ ok: boolean; url?: string; error?: string }>('/api/open', 'POST', { path: url }),
  monitorItemCaption: (key: string, text: string) => request<{ ok: boolean }>('/api/monitor/item/caption', 'POST', { key, text }),
  monitorDeleteItems: (ids: string[]) => request<{ ok: boolean; removed: number }>('/api/monitor/items/delete', 'POST', { ids }),
  monitorClearItems: () => request<{ ok: boolean; removed: number; resetSeen: boolean }>('/api/monitor/items/clear', 'POST', {}),

  /* 浏览器登录态管理（对标订阅辅助） */
  benchStatus: () => request<BenchStatus>('/api/bench/status'),
  benchLoginStart: (platform: string) => request<{ ok: boolean; hint?: string; error?: string }>('/api/bench/login/start', 'POST', { platform }),
  benchLoginPoll: (platform = '') => request<{ ok: boolean; done?: boolean; loggedIn?: boolean; qr?: string; keys?: string[]; hint?: string; error?: string }>('/api/bench/login/poll', 'POST', { platform }),
  benchLoginConfirm: () => request<{ ok: boolean; loggedIn?: boolean; keys?: string[]; error?: string }>('/api/bench/login/confirm', 'POST', {}),
  benchLoginClose: () => request<{ ok: boolean }>('/api/bench/login/close', 'POST', {}),
  benchLoginClear: (platform: string) => request<{ ok: boolean }>('/api/bench/login/clear', 'POST', { platform }),
  benchLoginSync: (platform: string) => request<{ ok: boolean; hint?: string; error?: string }>('/api/bench/login/sync', 'POST', { platform }),

  scriptsStatus: (category = '', keyword = '') =>
    request<ScriptsState>(`/api/scripts/status?category=${encodeURIComponent(category)}&keyword=${encodeURIComponent(keyword)}`),
  scriptsAdd: (body: Record<string, unknown>) => request<{ ok: boolean; duplicate?: boolean; item?: ScriptItem }>('/api/scripts/add', 'POST', body),
  scriptsDelete: (ids: string[]) => request<{ ok: boolean; removed: number }>('/api/scripts/delete', 'POST', { ids }),
  scriptsUpdate: (body: Record<string, unknown>) => request<{ ok: boolean }>('/api/scripts/update', 'POST', body),
  scriptsAddCategory: (name: string, keywords = '') =>
    request<{ ok: boolean; categories: string[] }>('/api/scripts/category', 'POST', { name, keywords }),
  scriptsDeleteCategory: (name: string) =>
    request<{ ok: boolean; categories: string[] }>('/api/scripts/category/delete', 'POST', { name }),
  scriptsReclassify: () =>
    request<{ ok: boolean; changed: number; total: number; categories: string[] }>('/api/scripts/reclassify', 'POST', {}),
  scriptsAnalyze: (text: string, title = '') =>
    request<{ ok: boolean; keywords: string[]; roleCounts: Record<string, number>; outline: { role: string; text: string }[]; sentenceCount: number; charCount: number; estimatedSeconds: number }>('/api/scripts/analyze', 'POST', { text, title }),
  scriptsRewrite: (body: Record<string, unknown>) =>
    request<{ ok: boolean; text: string; engine: string; analysis?: Record<string, unknown>; hooks?: string[]; framework?: string; originality?: number }>('/api/scripts/rewrite', 'POST', body),
  scriptsCompose: (body: Record<string, unknown>) =>
    request<{ ok: boolean; outline: string[]; text: string; engine: string; count: number; analysis?: Record<string, unknown>; hooks?: string[]; framework?: string; originality?: number }>('/api/scripts/compose', 'POST', body),
  scriptsExport: (ids: string[], format = 'md') => request<{ ok: boolean; file: string; count: number }>('/api/scripts/export', 'POST', { ids, format }),
  scriptsExportDraft: (text: string, title = '二次创作稿') =>
    request<{ ok: boolean; file: string; blocks: number; size: number }>('/api/scripts/export-docx', 'POST', { text, title }),
}

export type MonitorAccount = {
  id: string; name: string; platform: string; url: string; intervalMin: number;
  enabled: boolean; lastCheck: number; lastNew: number; lastError: string; created: number
}
export type MonitorItem = {
  key: string; id: string; accountId: string; accountName: string; platform: string;
  title: string; url: string; cover: string; duration?: number; published: string;
  author: string; text: string; category: string; isNew: boolean; collectedAt: number;
  quality?: string; resolution?: string; likeCount?: number; commentCount?: number;
  collectCount?: number; shareCount?: number; kind?: string
}
export type MonitorDeconstructItem = {
  key: string; title: string; url: string; platform: string; accountName: string;
  analyzedChars: number; textMissing: boolean;
  hook: { text: string; type: string }
  viewpoints: string[]
  structure: { pattern: string; stages: { role: string; text: string }[]; sentenceCount: number }
  audience: { label: string; reason: string }
  hotspots: string[]
  keywords: string[]
}
export type MonitorDeconstruct = {
  ok: boolean; count: number; items: MonitorDeconstructItem[]
  summary: { count: number; hookTypes: { type: string; count: number }[]; topKeywords: string[]; commonStructure: string; textMissingCount: number }
}
export type MonitorOpportunity = {
  ok: boolean; count: number; keywords: string[]
  topics: { title: string; keyword: string; source: string; platform: string }[]
  angles: { title: string; template: string; keyword: string; from: string; reason: string }[]
  views: { view: string; from: string; migration: string }[]
  expressions: { direction: string; count: number; advice: string }[]
}
export type MonitorState = {
  ok: boolean; accounts: MonitorAccount[]; items: MonitorItem[]; itemCount: number;
  newCount: number; auto: boolean; intervalMin: number; legacyCount?: number;
  platforms: { id: string; label: string }[]
  login?: Record<string, { loggedIn: boolean; keys: string[] }>
}
export type ScriptItem = {
  id: string; digest: string; text: string; title: string; source: string;
  platform: string; category: string; note: string; rewrite: string; at: number;
  keywords?: string[]; structure?: string
}
export type ScriptsState = {
  ok: boolean; items: ScriptItem[]; categories: string[]; counts: Record<string, number>; total: number
}
export type BenchStatus = {
  ok: boolean; browserReady: boolean; browser: string
  platforms: Record<string, { label: string; loggedIn: boolean; keys: string[]; hasSession: boolean; canSyncMonitor: boolean }>
  login: { active: boolean; platform: string } | null
}

export type { CaptionJob, ClearScope, ComponentsState, Format, HistoryItem, Parsed, Settings, Task }
