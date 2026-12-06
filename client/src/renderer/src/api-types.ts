/** 网关（wxhook.server）各接口返回的数据结构。字段名与服务端一致。 */

export interface Status {
  weixin_pid: number | null
  storage_root: string | null
  storage_error: string | null
  gateway_results_file: boolean
  db_keys: string
  /** [仍能解密的密钥数, 数据目录里的库数]；核对不了为 null */
  db_keys_verified: [number, number] | null
  self_wxid: string
  dll_version: string
  queue: { queued: number; running: number } | null
  automation: boolean
}

/** 消息面板的一行（服务端已按展示需要整理好字段） */
export interface RecentMessage {
  time: string
  chat: string
  chat_id: string
  source: 'group' | 'private'
  sender: string
  sender_id: string
  self: boolean
  kind: string
  text: string
  summary: string | null
  desc: string | null
  file_name: string | null
  image: { url: string | null; width: number; height: number } | null
  svrid: string
}

export type AutoreplyScope = 'all' | 'group' | 'whitelist' | 'blacklist'

export interface AutoreplySettings {
  enabled: boolean
  scope: AutoreplyScope
  whitelist: string[]
  blacklist: string[]
  keyword_enabled: boolean
}

export interface Keyword {
  id: number
  keyword: string
  reply: string
  created_at: number
}

export type AiFormat = 'openai' | 'anthropic' | 'gemini'

export interface AiSettings {
  enabled: boolean
  base_url: string
  format: AiFormat
  model: string
  api_key: string
  /** 系统提示词；留空保存表示恢复默认 */
  prompt: string
  /** 内置的默认提示词（只有读取接口返回，界面"恢复默认"用） */
  default_prompt?: string
}

export type TaskStatus = 'pending' | 'running' | 'done' | 'failed' | 'cancelled'

export interface Task {
  id: number
  /** 发送时刻：Unix 时间戳（秒） */
  run_at: number
  text: string
  image: string
  file: string
  contacts: { wxid: string; name: string }[]
  status: TaskStatus
  note: string
  created_at: number
  started_at: number | null
  finished_at: number | null
  counts: { total: number; sent: number; failed: number; pending: number }
}

export interface TaskPart {
  kind: string
  id: string
  state: string
  error: string | null
}

export type TaskResultState = 'pending' | 'sending' | 'sent' | 'failed' | 'skipped'

export interface TaskResult {
  wxid: string
  name: string
  is_group: boolean
  state: TaskResultState
  parts: TaskPart[]
  error: string | null
  done_at: number | null
}

export interface TaskDetail extends Task {
  results: TaskResult[]
}

export interface AppSettingsModel {
  auto_download: boolean
  offline_notify: boolean
  channels: { wecom: boolean; dingtalk: boolean }
  webhooks: { wecom: string; dingtalk: string }
}

export interface Contact {
  username: string
  nickname: string
  remark: string
  alias: string
  display_name: string
  is_chatroom: boolean
}

export interface Chatroom {
  username: string
  display_name: string
  owner: string
  members: Contact[]
}

export interface QueueItem {
  id: string
  kind: string
  to: string
  state: 'queued' | 'running' | 'sent' | 'failed'
  error: string | null
  enqueued_at: number
  started_at: number | null
  done_at: number | null
}
