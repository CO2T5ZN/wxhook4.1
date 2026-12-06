import type {
  AiSettings,
  AppSettingsModel,
  AutoreplyScope,
  AutoreplySettings,
  Chatroom,
  Contact,
  Keyword,
  QueueItem,
  RecentMessage,
  Status,
  Task,
  TaskDetail,
  TaskStatus
} from './api-types'

/** 构建变量 VITE_WXHOOK_API：把网关地址整体换成别的地址（不常用）。 */
const FIXED_BASE = (import.meta.env.VITE_WXHOOK_API as string | undefined) || ''
let base = FIXED_BASE || 'http://127.0.0.1:8765'

/** 界面启动前调用：按主进程实际的网关端口设置地址（环境变量 WXHOOK_CLIENT_PORT 可改）。 */
export function setApiBase(url: string): void {
  if (!FIXED_BASE) base = url.replace(/\/+$/, '')
}

/** 网关地址，不带末尾斜杠。 */
export function apiBase(): string {
  return base
}
const REQUEST_TIMEOUT = 8000

export class ApiError extends Error {
  status: number
  constructor(message: string, status: number) {
    super(message)
    this.status = status
  }
}

type Query = Record<string, string | number | boolean | undefined>

function queryString(query: Query): string {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== '') params.set(key, String(value))
  }
  const text = params.toString()
  return text ? `?${text}` : ''
}

/** 请求根本没发出去 / 响应读不到（连接被拒、跨来源被拦）时的提示。界面把它当成"连不上网关"，所以网关那边的
 *  未处理异常必须回带跨来源头的 JSON 500，否则这里只会显示这一句（2026-12-05 AI 测试连接就被这样误报过）。 */
function unreachable(): ApiError {
  return new ApiError(`连不上网关（${apiBase()}）：请确认网关已启动，且是和客户端配套的版本`, 0)
}

/** 把接口的错误响应变成一句可以给用户看的话。 */
export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message
  if (error instanceof Error) {
    if (/Failed to fetch|NetworkError|Load failed/i.test(error.message)) return unreachable().message
    return error.message
  }
  return String(error)
}

/** timeoutMs：个别接口要等很久（测试 AI 连接、下载图片），单独放宽 */
export async function request<T>(method: string, path: string, body?: unknown, query: Query = {}, timeoutMs = REQUEST_TIMEOUT): Promise<T> {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), timeoutMs)
  let response: Response
  try {
    response = await fetch(`${apiBase()}${path}${queryString(query)}`, {
      method,
      signal: controller.signal,
      headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body)
    })
  } catch (e) {
    clearTimeout(timer)
    if (e instanceof DOMException && e.name === 'AbortError') throw new ApiError(`请求网关超时（${path}）`, 0)
    throw unreachable()
  } finally {
    clearTimeout(timer)
  }
  const text = await response.text()
  let data: unknown = null
  if (text) {
    try {
      data = JSON.parse(text)
    } catch {
      data = null
    }
  }
  if (!response.ok) {
    const detail = (data as { detail?: unknown; error?: unknown } | null)?.detail
    const raw = (data as { error?: unknown } | null)?.error
    let message = ''
    if (typeof detail === 'string') message = detail
    else if (typeof raw === 'string') message = raw
    else if (Array.isArray(detail)) message = '提交的内容不符合要求，请检查后重试'
    else {
      // 不是 JSON 的错误响应（别的程序占了端口、旧版本服务等）：把正文的开头带出来，比只有一个状态码好判断
      const excerpt = text.replace(/\s+/g, ' ').trim().slice(0, 120)
      message = `网关返回 HTTP ${response.status}${excerpt ? `：${excerpt}` : ''}`
    }
    throw new ApiError(message, response.status)
  }
  return data as T
}

export const api = {
  status: () => request<Status>('GET', '/api/status'),

  recent: (limit = 50, source = 'all') =>
    request<{ count: number; messages: RecentMessage[] }>('GET', '/api/messages/recent', undefined, { limit, source }),

  contacts: (query = '') =>
    request<{ count: number; contacts: Contact[] }>('GET', '/api/contacts', undefined, { query }),
  chatrooms: () => request<{ count: number; chatrooms: Chatroom[] }>('GET', '/api/chatrooms'),

  queueItem: (id: string) => request<{ ok: boolean; item: QueueItem }>('GET', '/api/queue', undefined, { id }),

  autoreplySettings: () => request<AutoreplySettings>('GET', '/api/autoreply/settings'),
  saveAutoreplySettings: (patch: Partial<AutoreplySettings>) =>
    request<AutoreplySettings>('PUT', '/api/autoreply/settings', patch),
  keywords: () => request<{ count: number; keywords: Keyword[] }>('GET', '/api/autoreply/keywords'),
  addKeyword: (keyword: string, reply: string) =>
    request<{ ok: boolean; keyword: Keyword }>('POST', '/api/autoreply/keywords', { keyword, reply }),
  updateKeyword: (id: number, keyword: string, reply: string) =>
    request<{ ok: boolean; keyword: Keyword }>('PUT', `/api/autoreply/keywords/${id}`, { keyword, reply }),
  removeKeyword: (id: number) => request<{ ok: boolean }>('DELETE', `/api/autoreply/keywords/${id}`),
  aiSettings: () => request<AiSettings>('GET', '/api/autoreply/ai'),
  saveAiSettings: (patch: Partial<AiSettings>) => request<AiSettings>('PUT', '/api/autoreply/ai', patch),
  /** 用界面上的配置（不传用已保存的）问模型一句话。接口限流（429）时网关每 3 秒重试、最长 120 秒，超时留出余量 */
  testAi: (config?: Partial<AiSettings>) =>
    request<{ ok: boolean; reply: string }>('POST', '/api/autoreply/ai/test', config ?? {}, {}, 130000),

  tasks: (status?: TaskStatus, limit = 200) =>
    request<{ count: number; tasks: Task[] }>('GET', '/api/schedule/tasks', undefined, { status, limit }),
  task: (id: number) => request<TaskDetail>('GET', `/api/schedule/tasks/${id}`),
  createTask: (body: { run_at: number; text?: string; image_path?: string; file_path?: string; contacts: string[] }) =>
    request<{ ok: boolean; task: Task }>('POST', '/api/schedule/tasks', body),
  cancelTask: (id: number) => request<{ ok: boolean; task: Task }>('POST', `/api/schedule/tasks/${id}/cancel`),

  appSettings: () => request<AppSettingsModel>('GET', '/api/settings'),
  saveAppSettings: (patch: Record<string, unknown>) =>
    request<{ ok: boolean; settings: AppSettingsModel }>('PUT', '/api/settings', patch),
  testNotify: (channel: 'wecom' | 'dingtalk', url?: string) =>
    request<{ ok: boolean; response: Record<string, unknown> }>('POST', '/api/settings/notify/test', { channel, url }),

  /** 手动下载某条图片消息（"图片未下载"时用）。网关最多等 45 秒，这里留出余量 */
  downloadImage: (chatId: string, svrid: string) =>
    request<{ ok: boolean; images: { path: string; variant: string }[] }>(
      'POST',
      '/api/image/save',
      { to: chatId, svrid, variant: 'best', wait: 45 },
      {},
      55000
    )
}

/** 实时消息的 WebSocket 地址 */
export function wsUrl(path = '/ws/messages'): string {
  return `${apiBase().replace(/^http/, 'ws')}${path}`
}

export type { AutoreplyScope }
