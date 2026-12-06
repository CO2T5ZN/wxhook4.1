/**
 * 关闭窗口 / 退出程序的走向，以及托盘右键菜单的定义。
 * 纯逻辑，不依赖 electron 的运行时（类型除外），方便单测；和窗口、托盘打交道的部分在 index.ts 和 tray.ts。
 *
 * 有了托盘之后"关闭窗口"和"退出程序"是两件事：关窗口默认只是收进托盘，程序继续在后台运行；只有明确退出才结束进程。
 */
import type { MenuItemConstructorOptions } from 'electron'

export interface LifecycleOptions {
  /** 此刻有没有托盘可用。托盘没建起来（图标文件缺失等）时没有地方可收，关闭就是真正的关闭 */
  hasTray(): boolean
}

export class Lifecycle {
  private quitting = false
  private hiddenBefore = false

  constructor(private readonly options: LifecycleOptions) {}

  /** 程序要退出了（退出流程已经开始，或者系统要关机注销）。之后窗口再关闭就放行，不再收进托盘 */
  requestQuit(): void {
    this.quitting = true
  }

  /** 窗口要关闭了，问一下去向：收进托盘，还是放行关闭 */
  onClose(): 'hide' | 'quit' {
    return this.quitting || !this.options.hasTray() ? 'quit' : 'hide'
  }

  /** 窗口收进了托盘。第一次收起返回 true，调用方据此提示一次"程序还在后台运行" */
  noteHidden(): boolean {
    const first = !this.hiddenBefore
    this.hiddenBefore = true
    return first
  }
}

/** 托盘图标上两个动作：左键单击 / 菜单里的"打开主界面"，以及菜单里的"退出" */
export interface TrayActions {
  show(): void
  quit(): void
}

/** 托盘右键菜单 */
export function trayMenuTemplate(actions: TrayActions): MenuItemConstructorOptions[] {
  return [
    { label: '打开主界面', click: actions.show },
    { type: 'separator' },
    { label: '退出', click: actions.quit }
  ]
}
