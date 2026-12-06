import { describe, expect, it } from 'vitest'
import { fmtBytes, fmtDateTime, fmtTaskTime, localTimestamp, todayString } from '../src/renderer/src/format'

describe('时间与大小的显示', () => {
  it('定时任务的时间：今天的写今天，其它写月-日', () => {
    const now = new Date(2026, 11, 5, 14, 0, 0)
    expect(fmtTaskTime(new Date(2026, 11, 5, 18, 30).getTime() / 1000, now)).toEqual({ when: '今天 18:30', date: '2026-12-05' })
    expect(fmtTaskTime(new Date(2026, 9, 1, 9, 5).getTime() / 1000, now)).toEqual({ when: '10-01 09:05', date: '2026-10-01' })
    expect(fmtTaskTime(new Date(2027, 0, 2, 0, 0).getTime() / 1000, now).when).toBe('01-02 00:00')
  })

  it('本地日期时间转时间戳（秒），与显示互为逆运算', () => {
    const stamp = localTimestamp('2026-12-05', '18:30')
    const d = new Date(stamp * 1000)
    expect([d.getFullYear(), d.getMonth() + 1, d.getDate(), d.getHours(), d.getMinutes()]).toEqual([2026, 12, 5, 18, 30])
    expect(Number.isInteger(stamp)).toBe(true)
    expect(Number.isNaN(localTimestamp('', ''))).toBe(true)
  })

  it('完整时间与大小', () => {
    const d = new Date(2026, 0, 2, 3, 4, 5)
    expect(fmtDateTime(d.getTime() / 1000)).toBe('2026-01-02 03:04:05')
    expect(fmtDateTime(null)).toBe('')
    expect([fmtBytes(0), fmtBytes(512), fmtBytes(2048), fmtBytes(5 * 1024 * 1024)]).toEqual(['', '512 B', '2.0 KB', '5.0 MB'])
    expect(todayString(new Date(2026, 11, 5))).toBe('2026-12-05')
  })
})
