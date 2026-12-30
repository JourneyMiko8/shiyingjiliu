export type Page = 'download' | 'caption' | 'channels' | 'library' | 'vtranslate' | 'workbench' | 'monitor' | 'scripts'
export type Theme = 'light' | 'dark'

export type Format = {
  id: string
  label: string
  ext: string
  height: number
  width: number
  size: number
  hasAudio: boolean
  directUrl: string
  source: string
}

export type Parsed = {
  id: string
  title: string
  author: string
  cover: string
  duration: number
  platform: string
  webpageUrl: string
  kind?: '图文' | '视频'
  images?: string[]
  formats: Format[]
}

export type Task = {
  id: string
  url?: string
  title: string
  label: string
  cover?: string
  platform?: string
  percent: number
  speed: string
  status: 'running' | 'completed' | 'failed' | 'cancelled'
  error: string
  file: string
  dir?: string
  step?: string
  created: number
}

export type HistoryItem = {
  id: string
  title: string
  url: string
  label: string
  file: string
  dir?: string
  cover?: string
  size?: number
  platform: string
  at: number
}

export type CaptionJob = {
  id: string
  url: string
  title: string
  author: string
  platform: string
  kind: string
  model: string
  text: string
  status: 'running' | 'completed' | 'failed'
  step: string
  progress: number
  error: string
  file: string
  created: number
}

export type WxRecord = {
  id: string
  title: string
  author: string
  cover: string
  duration: number
  size: number
  videoUrl: string
  decryptKey: string
  browseTime: string
  candidateCount: number
  pageUrl: string
}

export type Settings = {
  dir: string
  wxDir?: string
  cookieBrowser: string
  setupDone?: boolean
}

export type LibraryItem = {
  id: string
  file: string
  dir: string
  title: string
  platform: string
  author: string
  date: string
  workId: string
  url: string
  cover: string
  size: number
  at: number
  ext: string
  kind: '图文' | '视频'
  currentName: string
  standardName: string
  needRename: boolean
  transcript: string
}

export type LibraryState = {
  ok: boolean
  items: LibraryItem[]
  platforms: string[]
  authors: string[]
  dates: string[]
  pattern: string
  pruned?: number
}

export type ClearScope = 'all' | 'link' | 'wx' | 'caption' | 'library' | 'vtranslate' | 'fjkit'

export type ComponentInfo = {
  id: string
  name: string
  desc: string
  size: string
  pack: string
  packFound?: string
  installed: boolean
  fileDetail?: { file: string; bytes: number }[]
  packReady: boolean
  canDownload?: boolean
  job?: { status: 'downloading' | 'done' | 'error'; pct: number; bytes?: number; total?: number; file?: string; files?: number; of?: number; error?: string } | null
}

export type ComponentsState = {
  compDir: string
  components: ComponentInfo[]
}

export type Cue = {
  start: number
  end: number
  text: string
  translated?: string
  source?: string
}

export type VTranslateTask = {
  id: string
  file: string
  name: string
  stem?: string
  out: string
  txt: string
  srt?: string
  cues?: string
  ass?: string
  mp4?: string
  report?: string
  format: string
  target: string
  source: string
  model: string
  engine?: string
  output?: string
  vadFilter?: boolean
  bilingual?: boolean
  status: 'running' | 'completed' | 'failed'
  step: string
  percent: number
  usedSource: string
  usedEngine?: string
  segments: number
  qc?: Record<string, unknown>
  error: string
  created: number
}

export type VTranslateState = {
  ok: boolean
  outDir: string
  models: { en2zh: boolean; zh2en: boolean }
  ocr: boolean
  burn: boolean
  llmReady: boolean
  llmModel: string
  glossaryCount: number
  tasks: VTranslateTask[]
  langs: { id: string; label: string }[]
  sources: { id: string; label: string }[]
  engines: { id: string; label: string }[]
  outputs: { id: string; label: string }[]
  formats?: { id: string; label: string }[]
}

export type VtSourceFile = { name: string; path: string; size: number; at: number }

export type FjModule = { id: string; name: string; desc: string }

export type FjTask = {
  id: string
  module: string
  name: string
  status: 'running' | 'completed' | 'failed'
  step: string
  percent: number
  out: string
  files: string[]
  resultType: string
  count?: number
  items?: { id: string; name: string; orientation: string; duration: number; verdict: string; reasons: string[] }[]
  error: string
  created: number
}

export type FjState = {
  ok: boolean
  modules: FjModule[]
  outDir: string
  tasks: FjTask[]
}

export const platformNames: Record<string, string> = {
  douyin: '抖音',
  xhs: '小红书',
  bilibili: '哔哩哔哩',
  youtube: 'YouTube',
  kuaishou: '快手',
  weixin: '视频号',
  web: '网页视频',
  '本地': '本地',
}

// 全局平台分类的单一数据源：顺序、短名与低饱和语义色
export const PLATFORM_ORDER = ['抖音', '快手', '小红书', '视频号', '哔哩哔哩', 'YouTube', '网页视频', '本地'] as const
export const PLATFORM_META: Record<string, { short: string; tone: string }> = {
  '抖音': { short: '抖', tone: 'ink' },
  '快手': { short: '快', tone: 'amber' },
  '小红书': { short: '红', tone: 'rose' },
  '视频号': { short: '视', tone: 'jade' },
  '哔哩哔哩': { short: 'B', tone: 'sky' },
  'YouTube': { short: 'YT', tone: 'crimson' },
  '网页视频': { short: '网', tone: 'slate' },
  '本地': { short: '本', tone: 'slate' },
  '未分类': { short: '—', tone: 'slate' },
}

// 后端不同模块混用平台 key 与中文名，统一归一到中文标签再参与筛选与展示
export function platformLabel(raw?: string): string {
  const v = String(raw || '').trim()
  if (!v) return '未分类'
  return platformNames[v] || v
}

export function formatSize(bytes: number): string {
  if (!bytes || bytes <= 0) return '—'
  const units = ['B', 'KB', 'MB', 'GB']
  let n = bytes
  let i = 0
  while (n >= 1024 && i < units.length - 1) {
    n /= 1024
    i++
  }
  return `${n.toFixed(n >= 100 || i === 0 ? 0 : 1)} ${units[i]}`
}

export function formatDuration(sec: number): string {
  if (!sec || sec <= 0) return ''
  const m = Math.floor(sec / 60)
  const s = Math.floor(sec % 60)
  return `${m}:${String(s).padStart(2, '0')}`
}

export function formatTime(ms: number): string {
  const d = new Date(ms)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}
