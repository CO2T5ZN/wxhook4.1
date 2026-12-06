import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from 'node:fs'
import { dirname } from 'node:path'
import type { AppSettings } from '../shared/types'

/** 客户端自己的设置（JSON 文件，放在用户数据目录）。先写临时文件再改名，避免写一半留下坏文件。 */
export class SettingsStore {
  private data: Record<string, string> = {}

  constructor(private readonly file: string) {
    if (existsSync(file)) {
      try {
        const parsed: unknown = JSON.parse(readFileSync(file, 'utf8'))
        if (parsed && typeof parsed === 'object') {
          for (const [key, value] of Object.entries(parsed as Record<string, unknown>)) {
            if (typeof value === 'string') this.data[key] = value
          }
        }
      } catch {
        this.data = {} // 文件坏了就当空设置，不让客户端起不来
      }
    }
  }

  get(): AppSettings {
    return { ...this.data }
  }

  /** 合并保存；值为空表示删除这一项。 */
  update(patch: Partial<AppSettings>): AppSettings {
    const next: Record<string, string> = { ...this.data }
    for (const [key, value] of Object.entries(patch)) {
      if (value) next[key] = value
      else delete next[key]
    }
    mkdirSync(dirname(this.file), { recursive: true })
    const tmp = `${this.file}.tmp`
    writeFileSync(tmp, JSON.stringify(next, null, 2), 'utf8')
    renameSync(tmp, this.file)
    this.data = next
    return this.get()
  }
}
