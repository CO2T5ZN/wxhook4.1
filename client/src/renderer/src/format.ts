/** 时间、大小等的显示格式。 */

const pad = (n: number): string => String(n).padStart(2, '0')

export function fmtClock(date: Date): string {
  return `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
}

export function fmtDateTime(seconds: number | null | undefined): string {
  if (!seconds) return ''
  const d = new Date(seconds * 1000)
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`
}

/** 定时任务列表里的时间：今天的写"今天 18:30"，其它写"12-05 18:30"。第二行是完整日期。 */
export function fmtTaskTime(seconds: number, now = new Date()): { when: string; date: string } {
  const d = new Date(seconds * 1000)
  const sameDay =
    d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth() && d.getDate() === now.getDate()
  const hm = `${pad(d.getHours())}:${pad(d.getMinutes())}`
  return {
    when: sameDay ? `今天 ${hm}` : `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${hm}`,
    date: `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
  }
}

export function fmtBytes(bytes: number): string {
  if (!bytes) return ''
  const units = ['B', 'KB', 'MB', 'GB']
  let value = bytes
  let i = 0
  while (value >= 1024 && i < units.length - 1) {
    value /= 1024
    i += 1
  }
  return `${value >= 100 || i === 0 ? Math.round(value) : value.toFixed(1)} ${units[i]}`
}

/** 本地日期 + 时间（精确到分）→ Unix 时间戳（秒）；任一项为空或格式不对返回 NaN */
export function localTimestamp(date: string, time: string): number {
  if (!date || !time) return NaN
  return new Date(`${date}T${time}:00`).getTime() / 1000
}

export function todayString(now = new Date()): string {
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`
}
