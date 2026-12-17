const TOKEN_KEY = 'cp_token'

export type UserRole = 'admin' | 'user'

export interface UserAccount {
  id: number
  username: string
  user_name?: string
  display_name: string
  role: UserRole
  super_user: boolean
  enabled: boolean
  created: number
  updated: number
  last_login: number
}

export interface CreateUserInput {
  username: string
  password: string
  display_name?: string
  role?: UserRole
  enabled?: boolean
}

export interface UpdateUserInput {
  username?: string
  display_name?: string
  role?: UserRole
  enabled?: boolean
}

export type AiProtocol = 'openai_chat' | 'openai_responses' | 'anthropic' | 'gemini'

export interface AiProvider {
  id: string
  label: string
  protocol: AiProtocol
  base_url: string
}

export interface AiModelConnectionInput {
  id: string
  protocol: AiProtocol
  base_url: string
  api_key?: string
}

export interface AiProfileInput extends AiModelConnectionInput {
  name: string
  provider: string
  model: string
}

export interface AiProfile extends Omit<AiProfileInput, 'api_key'> {
  api_key_set: boolean
}

export interface AiSettingsInput {
  profiles: AiProfileInput[]
  primary_id: string | null
  fallback_ids: string[]
}

export interface AiSettings extends Omit<AiSettingsInput, 'profiles'> {
  providers: AiProvider[]
  profiles: AiProfile[]
}

export interface FileOrganizeChange {
  original_name: string
  new_name: string
  original_path: string
  new_path: string
}

export interface FileOrganizePlanItem extends FileOrganizeChange {
  action: 'change' | 'unchanged' | 'conflict'
  reason: string
}

export interface FileOrganizeUnrecognized {
  name: string
  path: string
  reason: string
}

export interface FileOrganizeRun {
  changed?: number
  id: string
  path: string
  status: 'scanning' | 'cancelled' | 'ready' | 'applying' | 'completed' | 'failed'
  backend: 'quark' | 'openlist'
  unreadable_directories: string[]
  cleaned_directories?: string[]
  retained_directories?: string[]
  progress: {
    stage: 'listing' | 'catalog' | 'identifying' | 'checking' | 'cleaning'
    directories: number
    videos: number
    pending: number
    processed: number
    ambiguous_videos?: number
    catalog_checked: number
    ai_inputs: number
    ai_errors: number
    read_retries: number
  }
  plan: FileOrganizePlanItem[]
  unrecognized?: FileOrganizeUnrecognized[]
  items: FileOrganizeChange[]
  skipped: number
  failed: number
  error: string
}

export type TransferStatus = 'queued' | 'running' | 'ai_unavailable' | 'pending' | 'partial' | 'success'

const transferStages = {
  preparing: { label: '核对分集与网盘' },
  searching: { label: '搜索 PanSou', unit: '组关键词' },
  gap_searching: { label: '逐集补搜 PanSou', unit: '组关键词' },
  scanning: { label: '检查夸克分享', unit: '个分享' },
  matching: { label: '匹配分集', unit: '批候选' },
  transferring: { label: '转存到网盘', unit: '集' },
  recovering: { label: '核对待转存文件', unit: '集' }
} as const

interface TransferProgress {
  transfer_status?: TransferStatus | '' | null
  transfer_error?: string | null
  recovering?: boolean
  transfer_progress?: {
    stage: keyof typeof transferStages
    completed: number | null
    total: number | null
  } | null
  episode_counts?: { saved: number; expected: number | null; watermarked: number }
}

interface TransferSubmission extends TransferProgress {
  queued?: boolean
  error?: string
}

export interface StorageFieldOption {
  label: string
  value: string
}

export interface StorageFieldSpec {
  name: string
  label: string
  type: 'string' | 'text' | 'password' | 'number' | 'bool' | 'select'
  required: boolean
  default: any
  placeholder: string
  help: string
  secret: boolean
  options?: StorageFieldOption[]
  show_when?: Record<string, any>
}

export interface StorageDriverSpec {
  id: string
  label: string
  category: string
  category_label: string
  description: string
  default_mount: string
  tone: string
  icon_text: string
  pansou_type: string
  supports_capacity: boolean
  supports_share_transfer: boolean
  supports_ai_episode_transfer: boolean
  fields: StorageFieldSpec[]
}

export interface StorageCapacity {
  available: boolean
  total?: number
  used?: number
  free?: number
  percent?: number
  member_type?: string
  error?: string
  storage_id?: string
  storage_name?: string
  driver?: string
  driver_label?: string
  mount_path?: string
}

export interface StorageMount {
  id: string
  name: string
  driver: string
  driver_label: string
  category: string
  tone: string
  icon_text: string
  pansou_type: string
  supports_capacity: boolean
  supports_share_transfer: boolean
  supports_ai_episode_transfer: boolean
  mount_path: string
  is_primary: boolean
  disabled: boolean
  order: number
  movie_dir: string
  tv_dir: string
  cache_expiration: number
  order_by: string
  order_direction: string
  extract_folder: string
  remark: string
  addition: Record<string, any>
  secret_fields_set: string[]
  status: 'work' | 'error' | 'disabled' | 'untested'
  status_error: string
  last_checked: number
  created: number
  updated: number
}

export interface StorageMountInput {
  name: string
  driver: string
  mount_path: string
  movie_dir: string
  tv_dir: string
  is_primary: boolean
  disabled: boolean
  order: number
  cache_expiration: number
  order_by: string
  order_direction: string
  extract_folder: string
  remark: string
  addition: Record<string, any>
}

export interface StorageListResponse {
  items: StorageMount[]
  primary_id: string | null
  drivers: StorageDriverSpec[]
}

export interface StorageTestResult {
  ok: boolean
  count: number
  folders: string[]
  capacity: StorageCapacity
  driver: string
  driver_label: string
}

export interface StorageBrowseResult {
  path: string
  items: Array<{ name: string; is_dir: boolean; size: number; path: string }>
}

export interface Subscription extends TransferProgress {
  id: number
  keyword: string
  media_type?: string
  tmdb_id?: number
  season?: number | null
  year?: string
  vote?: number
  poster?: string
  backdrop?: string
  overview?: string
  best_title?: string
  best_url?: string
  new_count?: number
  save_dir?: string
  storage_id?: string
  storage_name?: string
  storage_driver?: string
  storage_driver_label?: string
  storage_mount_path?: string
  full_save_dir?: string
  last_run?: number
}

interface MediaSubscribeInput {
  title: string
  tmdb_id?: number
  media_type?: string
  year?: string
  season?: number
  poster?: string
  backdrop?: string
  vote?: number
  overview?: string
  unsubscribe?: boolean
  include_words?: string
  exclude_words?: string
  interval_min?: number
  save_dir?: string
  storage_id?: string
}

interface MediaSubscribeResult extends TransferSubmission {
  ok: boolean
  subscribed: boolean
  sub_id?: number
  transferred?: boolean
  best?: { title: string; save_dir: string; url?: string; file_count?: number }
}

interface RunSubscriptionResult extends TransferSubmission {
  keyword: string
  found: number
  saved: number
  best_title?: string
}

export type Watermark = 'unknown' | 'clean' | 'watermarked'
export type WatermarkMark = Exclude<Watermark, 'unknown'>

export interface TransferHistoryItem {
  id: number
  subscribe_id: number | null
  url: string
  pwd: string
  title: string
  source: string
  status: string
  errmsg: string
  created: number
  finished: number | null
  source_title?: string
  original_name?: string
  filename?: string
  target_path?: string
  resolution?: number
  action?: string
}

export interface SubscriptionEpisode {
  season: number
  episode_number: number
  title: string | null
  air_date: string | null
  state: 'missing' | 'pending' | 'saved'
  replacing?: boolean
  file_name: string | null
  file_id: string | null
  resolution: number | null
  watermark: Watermark
  source_url: string | null
  updated: number | string | null
}

export interface SubscriptionEpisodes extends TransferProgress {
  items: SubscriptionEpisode[]
}

const transferStatusLabels = {
  queued: { label: '已排队', type: 'info' },
  running: { label: '正在优选转存', type: 'info' },
  ai_unavailable: { label: 'AI 服务暂不可用', type: 'warning' },
  pending: { label: '待转存', type: 'warning' },
  partial: { label: '部分已入库', type: 'warning' },
  success: { label: '已入库', type: 'success' }
} as const

type TransferStatusInfo = (typeof transferStatusLabels)[TransferStatus]

export function transferStatusInfo(status: TransferStatus): TransferStatusInfo
export function transferStatusInfo(status?: TransferProgress['transfer_status']): TransferStatusInfo | undefined
export function transferStatusInfo(status?: TransferProgress['transfer_status']) {
  return status ? transferStatusLabels[status] : undefined
}

export function queuedTransferStatus(result: TransferSubmission) {
  if (result.transfer_status === 'running') return 'running'
  if (result.transfer_status === 'queued' || result.queued) return 'queued'
}

export function isTransferActive(result: TransferProgress) {
  return result.recovering === true || !!queuedTransferStatus(result)
}

export function transferErrorText(result: TransferProgress) {
  const error = result.transfer_error?.trim()
  return error && error !== transferStatusInfo(result.transfer_status)?.label ? error : undefined
}

export function transferStageInfo(result: TransferProgress) {
  if (result.transfer_status !== 'running' || !result.transfer_progress) return
  const { stage, completed, total } = result.transfer_progress
  const info = transferStages[stage]
  if (!info) return
  const detail = 'unit' in info && completed !== null && total
    ? `${completed} / ${total} ${info.unit}`
    : undefined
  return { label: info.label, detail }
}

export function episodeCoverageText(result: TransferProgress) {
  const counts = result.episode_counts
  if (!counts || (!counts.expected && !counts.saved)) return
  const coverage = counts.expected ? `${counts.saved} / ${counts.expected}` : String(counts.saved)
  const upgrade = counts.watermarked ? ` · ${counts.watermarked} 集待升级` : ''
  return `已入库 ${coverage} 集${upgrade}`
}

export function createTransferPoller(refresh: () => void, { watchIdle = false } = {}) {
  const fastInterval = 2500
  const fastDuration = 60_000
  const slowInterval = 15_000
  let timer: number | undefined
  let startedAt: number | undefined

  function pause() {
    if (timer !== undefined) window.clearTimeout(timer)
    timer = undefined
  }

  function schedule(active: boolean) {
    pause()
    if (!active) {
      startedAt = undefined
      if (watchIdle) timer = window.setTimeout(refresh, slowInterval)
      return
    }
    const now = Date.now()
    startedAt ??= now
    timer = window.setTimeout(refresh, now - startedAt < fastDuration ? fastInterval : slowInterval)
  }

  function reset() {
    pause()
    startedAt = undefined
  }

  return { pause, schedule, reset }
}

export function token() { return localStorage.getItem(TOKEN_KEY) || '' }
export function setToken(t: string) { localStorage.setItem(TOKEN_KEY, t) }
export function clearToken() { localStorage.removeItem(TOKEN_KEY) }

let redirecting = false

async function request<T = any>(path: string, opts: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json' }
  if (token()) headers['Authorization'] = `Bearer ${token()}`
  const res = await fetch(`/api/v1${path}`, { ...opts, headers: { ...headers, ...(opts.headers as any) } })
  if (res.status === 401) {
    const errData = await res.json().catch(() => ({}))
    const errMsg = (typeof errData?.message === 'string' && errData.message)
      || (typeof errData?.detail === 'string' && errData.detail)
      || '未登录'
    // 只有「本来有 token」时才跳登录，且整个会话只跳一次，避免无 token 时无限刷新
    const had = !!token()
    if (had) clearToken()
    if (had && !redirecting && location.pathname !== '/login') {
      redirecting = true
      location.replace('/login')
    }
    throw new Error(errMsg)
  }
  const data = await res.json().catch(() => ({}))
  if (!res.ok) {
    const detail = data?.detail
    const validation = Array.isArray(detail)
      ? detail.map(issue => issue?.msg).filter((msg): msg is string => typeof msg === 'string').join('；')
      : ''
    const message = typeof data?.message === 'string' ? data.message : ''
    throw new Error(message || (typeof detail === 'string' && detail) || validation || `请求失败 (${res.status})`)
  }
  return data
}

export const api = {
  login: (username: string, password: string) =>
    request('/auth/login', { method: 'POST', body: JSON.stringify({ username, password }) }),
  me: () => request<UserAccount>('/auth/me'),
  updateProfile: (b: { username?: string; display_name?: string }) =>
    request<{ ok: boolean; user: UserAccount; access_token?: string }>('/auth/profile', {
      method: 'PUT',
      body: JSON.stringify(b)
    }),
  changePassword: (current_password: string, new_password: string) =>
    request<{ ok: boolean; access_token: string; user: UserAccount }>('/auth/change-password', {
      method: 'POST',
      body: JSON.stringify({ current_password, new_password })
    }),
  users: () => request<{ items: UserAccount[] }>('/users'),
  createUser: (b: CreateUserInput) =>
    request<{ ok: boolean; item: UserAccount }>('/users', { method: 'POST', body: JSON.stringify(b) }),
  updateUser: (id: number, b: UpdateUserInput) =>
    request<{ ok: boolean; item: UserAccount; access_token?: string }>(`/users/${id}`, {
      method: 'PUT',
      body: JSON.stringify(b)
    }),
  resetUserPassword: (id: number, new_password: string) =>
    request<{ ok: boolean; item: UserAccount; access_token?: string }>(`/users/${id}/reset-password`, {
      method: 'POST',
      body: JSON.stringify({ new_password })
    }),
  revokeUserSessions: (id: number) =>
    request<{ ok: boolean; item: UserAccount; self_revoked?: boolean }>(`/users/${id}/revoke-sessions`, {
      method: 'POST'
    }),
  deleteUser: (id: number) =>
    request<{ ok: boolean }>(`/users/${id}`, { method: 'DELETE' }),
  dashboard: (opts: boolean | { refresh?: boolean; force?: boolean; wait?: boolean } = false) => {
    const params = new URLSearchParams()
    if (typeof opts === 'boolean') {
      if (opts) params.set('refresh', 'true')
    } else if (opts) {
      if (opts.refresh) params.set('refresh', 'true')
      if (opts.force) params.set('force', 'true')
      if (opts.wait) params.set('wait', 'true')
    }
    const qs = params.toString()
    return request(`/dashboard${qs ? `?${qs}` : ''}`)
  },
  metrics: () => request('/dashboard/metrics'),
  files: (path: string) => request(`/files?path=${encodeURIComponent(path)}`),
  scanFileOrganization: (path: string, signal: AbortSignal) =>
    request<FileOrganizeRun>('/files/organize', { method: 'POST', body: JSON.stringify({ path }), signal }),
  fileOrganization: (id: string, signal: AbortSignal) =>
    request<FileOrganizeRun>(`/files/organize/${encodeURIComponent(id)}`, { signal }),
  cancelFileScan: (id: string, signal: AbortSignal) =>
    request<FileOrganizeRun>(`/files/organize/${encodeURIComponent(id)}/cancel`, { method: 'POST', signal }),
  reviewEmptyDirectories: (id: string) => request<{ directories: Record<string, string>; unreadable: number }>(`/files/organize/${encodeURIComponent(id)}/empty-directories`),
  cleanEmptyDirectories: (id: string, directories: Record<string, string>) => request<{ removed: string[]; retained: string[]; unverified: string[] }>(`/files/organize/${encodeURIComponent(id)}/empty-directories`, { method: 'POST', body: JSON.stringify(directories) }),
  applyFileOrganization: (id: string, signal: AbortSignal) =>
    request<FileOrganizeRun>(`/files/organize/${encodeURIComponent(id)}/apply`, { method: 'POST', signal }),
  rename: (path: string, name: string) =>
    request('/files/rename', { method: 'POST', body: JSON.stringify({ path, name }) }),
  mkdir: (path: string) =>
    request('/files/mkdir', { method: 'POST', body: JSON.stringify({ path }) }),
  remove: (path: string) =>
    request('/files/delete', { method: 'POST', body: JSON.stringify({ path }) }),
  move: (src_dir: string, dst_dir: string, names: string[]) =>
    request('/files/move', { method: 'POST', body: JSON.stringify({ src_dir, dst_dir, names }) }),
  search: (kw: string, cloud_types: string[] = ['quark', 'baidu', 'aliyun']) =>
    request('/search', { method: 'POST', body: JSON.stringify({ kw, cloud_types }) }),
  transfer: (url: string, pwd = '', title = '', save_dir = '/影视/_待整理', storage_id = '') =>
    request('/transfer', { method: 'POST', body: JSON.stringify({ url, pwd, title, save_dir, storage_id }) }),
  history: (limit = 100) => request<{ items: TransferHistoryItem[] }>(`/history?limit=${limit}`),
  subs: (signal?: AbortSignal) => request<{ items: Subscription[] }>('/subscribe', { signal }),
  calendar: () => request('/subscribe/calendar'),
  addSub: (b: any) => request('/subscribe', { method: 'POST', body: JSON.stringify(b) }),
  delSub: (id: number) => request(`/subscribe/${id}`, { method: 'DELETE' }),
  runSub: (id: number) => request<RunSubscriptionResult>(`/subscribe/${id}/run`, { method: 'POST' }),
  subEpisodes: (id: number, signal?: AbortSignal, sync = false) =>
    request<SubscriptionEpisodes>(`/subscribe/${id}/episodes${sync ? '?sync=true' : ''}`, { signal }),
  markEpisodeWatermark: (id: number, season: number, episode: number, b: { file_id: string; watermark: WatermarkMark }) =>
    request<SubscriptionEpisode>(`/subscribe/${id}/episodes/${season}/${episode}`, {
      method: 'PATCH',
      body: JSON.stringify(b)
    }),
  organizePreview: (path: string) => request(`/organize/preview?path=${encodeURIComponent(path)}`),
  organizeApply: (path: string, entries: any[]) =>
    request('/organize/apply', { method: 'POST', body: JSON.stringify({ path, entries }) }),
  recommend: (media = 'all') => request(`/recommend?media=${media}`),
  recommendSection: (key: string, page = 1) =>
    request(`/recommend/section?key=${encodeURIComponent(key)}&page=${page}`),
  discover: (media = 'movie', genre = '', year = '', sort = 'popularity.desc', page = 1) =>
    request(`/discover?media=${media}&genre=${encodeURIComponent(genre)}&year=${encodeURIComponent(year)}&sort=${sort}&page=${page}`),
  genres: (media = 'movie') => request(`/tmdb/genres?media=${media}`),
  tmdbSearch: (q: string, page = 1) => request(`/tmdb/search?q=${encodeURIComponent(q)}&page=${page}`),
  tmdbDetail: (media: string, id: number | string, signal?: AbortSignal) =>
    request(`/tmdb/detail?media=${encodeURIComponent(media)}&id=${id}`, { signal }),
  tmdbSeason: (id: number | string, season: number) =>
    request(`/tmdb/season?id=${id}&season=${season}`),
  mediaSubscribe: (b: MediaSubscribeInput) =>
    request<MediaSubscribeResult>('/media/subscribe', { method: 'POST', body: JSON.stringify(b) }),
  settings: () => request('/settings'),
  saveSettings: (b: any) => request('/settings', { method: 'PUT', body: JSON.stringify(b) }),
  aiSettings: () => request<AiSettings>('/settings/ai'),
  saveAiSettings: (b: AiSettingsInput) =>
    request<AiSettings>('/settings/ai', { method: 'PUT', body: JSON.stringify(b) }),
  listAiModels: (b: AiModelConnectionInput, signal: AbortSignal) =>
    request<{ models: string[] }>('/settings/ai/models', { method: 'POST', body: JSON.stringify(b), signal }),
  testAiProfile: (b: AiProfileInput) =>
    request<{ ok: true; latency_ms: number }>('/settings/ai/test', { method: 'POST', body: JSON.stringify(b) }),
  test: (t: string, payload?: Record<string, any>) =>
    payload
      ? request(`/settings/test/${t}`, { method: 'POST', body: JSON.stringify(payload) })
      : request(`/settings/test/${t}`),
  storages: () => request<StorageListResponse>('/storages'),
  storageDrivers: () => request<{ drivers: StorageDriverSpec[] }>('/storages/drivers'),
  createStorage: (b: StorageMountInput) =>
    request<{ ok: boolean; item: StorageMount }>('/storages', { method: 'POST', body: JSON.stringify(b) }),
  updateStorage: (id: string, b: StorageMountInput) =>
    request<{ ok: boolean; item: StorageMount }>(`/storages/${encodeURIComponent(id)}`, { method: 'PUT', body: JSON.stringify(b) }),
  deleteStorage: (id: string) =>
    request<{ ok: boolean }>(`/storages/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  setPrimaryStorage: (id: string) =>
    request<{ ok: boolean; item: StorageMount }>(`/storages/${encodeURIComponent(id)}/primary`, { method: 'POST' }),
  toggleStorage: (id: string, disabled: boolean) =>
    request<{ ok: boolean; item: StorageMount }>(`/storages/${encodeURIComponent(id)}/toggle`, {
      method: 'POST',
      body: JSON.stringify({ disabled })
    }),
  testStorage: (id: string) =>
    request<StorageTestResult>(`/storages/${encodeURIComponent(id)}/test`, { method: 'POST' }),
  testStorageDraft: (b: { id?: string; driver: string; addition: Record<string, any> }) =>
    request<StorageTestResult>('/storages/test', { method: 'POST', body: JSON.stringify(b) }),
  browseStorageDraft: (b: { id?: string; driver: string; addition: Record<string, any>; path?: string; dirs_only?: boolean }) =>
    request<StorageBrowseResult>('/storages/browse', { method: 'POST', body: JSON.stringify(b) }),
  storageCapacity: (id: string) =>
    request<StorageCapacity>(`/storages/${encodeURIComponent(id)}/capacity`)
}

export function fmtSize(n?: number, decimals = 2) {
  if (!n || n <= 0) return '0.00 B'
  const u = ['B', 'KB', 'MB', 'GB', 'TB', 'PB']
  let i = 0, v = n
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++ }
  return `${v.toFixed(i === 0 ? 0 : decimals)} ${u[i]}`
}
