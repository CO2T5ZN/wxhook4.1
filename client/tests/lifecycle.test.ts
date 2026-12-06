import { describe, expect, it, vi } from 'vitest'
import { Lifecycle, trayMenuTemplate } from '../src/main/lifecycle'

describe('Lifecycle：关闭窗口 / 退出程序', () => {
  it('有托盘时关闭窗口是收进托盘，不是退出', () => {
    const lifecycle = new Lifecycle({ hasTray: () => true })
    expect(lifecycle.onClose()).toBe('hide')
    expect(lifecycle.onClose()).toBe('hide') // 一直如此，不会收着收着就变成退出
  })

  it('没有托盘可收时，关闭就是退出', () => {
    const lifecycle = new Lifecycle({ hasTray: () => false })
    expect(lifecycle.onClose()).toBe('quit')
  })

  it('退出流程开始后，窗口的关闭放行（否则窗口关不掉，退出走不完）', () => {
    const lifecycle = new Lifecycle({ hasTray: () => true })
    lifecycle.requestQuit()
    expect(lifecycle.onClose()).toBe('quit')
  })

  it('第一次收进托盘要提示，之后不再提示', () => {
    const lifecycle = new Lifecycle({ hasTray: () => true })
    expect(lifecycle.noteHidden()).toBe(true)
    expect(lifecycle.noteHidden()).toBe(false)
  })

  it('托盘是运行中才有 / 没有的，按当下的情况判断', () => {
    let hasTray = false
    const lifecycle = new Lifecycle({ hasTray: () => hasTray })
    expect(lifecycle.onClose()).toBe('quit')
    hasTray = true
    expect(lifecycle.onClose()).toBe('hide')
  })
})

describe('托盘右键菜单', () => {
  it('两项：打开主界面、退出，各连到对应的动作', () => {
    const actions = { show: vi.fn(), quit: vi.fn() }
    const template = trayMenuTemplate(actions)
    expect(template.map((item) => ('label' in item ? item.label : item.type))).toEqual(['打开主界面', 'separator', '退出'])
    for (const item of template) if (item.click) (item.click as unknown as () => void)()
    expect(actions.show).toHaveBeenCalledTimes(1)
    expect(actions.quit).toHaveBeenCalledTimes(1)
  })
})
