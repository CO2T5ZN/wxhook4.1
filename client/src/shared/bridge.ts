import type { AppInfo, AppSettings, EnvCheck, ProcName, ProcStatus, ProcsPush, ProcsSnapshot } from './types'

/** 预加载脚本通过 contextBridge 暴露给界面的 window.wxhook。界面只能经由它和主进程打交道。 */
export interface WxhookBridge {
  app: {
    info(): Promise<AppInfo>
    /** 退出程序（退出前结束客户端自己启动的进程） */
    quit(): Promise<void>
    /**
     * 订阅"请求退出"——来自托盘右键菜单的"退出"，主进程已经把窗口显示出来。
     * 界面收到后先带着编号调 ackQuit()，返回 true（这次请求仍由界面负责）才弹确认框，用户确定后调 quit()。
     * 返回取消订阅的函数
     */
    onRequestQuit(listener: (id: number) => void): () => void
    /** 应答"请求退出"。返回 false：主进程等不及，已经改用系统的确认框，界面不用再弹 */
    ackQuit(id: number): Promise<boolean>
    /** 用系统浏览器打开 http / https 链接 */
    openExternal(url: string): Promise<void>
  }
  env: {
    /** 环境检测。exe：用户手选的安装目录；不传则自动查找 */
    check(exe?: string | null): Promise<EnvCheck>
    /** 打开目录选择框，返回选中的路径；取消返回 null */
    pickDir(): Promise<string | null>
  }
  settings: {
    get(): Promise<AppSettings>
    set(patch: Partial<AppSettings>): Promise<AppSettings>
  }
  procs: {
    snapshot(): Promise<ProcsSnapshot>
    /** 探测连接器和网关是否已经在运行（不动任何进程） */
    detect(): Promise<ProcsSnapshot>
    startServer(): Promise<ProcStatus>
    /** 端口上是旧版本的网关时，用户确认后调用：结束它并由客户端启动新版本（不动连接器和微信） */
    replaceServer(): Promise<ProcStatus>
    /** noRestart=true：没有可用密钥时不重启微信，连接器以"需要密钥"结束 */
    startConnector(options: { noRestart?: boolean }): Promise<ProcStatus>
    /** 重启微信并捕获密钥（会先停掉现有的连接器，包括不是本客户端启动的） */
    captureKeys(): Promise<ProcStatus>
    /** includeReused：连不是本客户端启动的连接器也结束 */
    stop(options: { name: ProcName; includeReused?: boolean }): Promise<ProcsSnapshot>
    /** 订阅进程状态和连接器输出；返回取消订阅的函数 */
    onPush(listener: (push: ProcsPush) => void): () => void
  }
  dialog: {
    /** 选一个本地文件（定时消息的图片 / 文件需要本机路径），取消返回 null */
    pickFile(kind: 'image' | 'file', title?: string): Promise<string | null>
  }
  /** 自绘标题栏的窗口按钮。窗口没有系统标题栏（AppInfo.frameless）时才有意义。 */
  window: {
    minimize(): Promise<void>
    /** 在最大化和还原之间切换，返回切换之后是否最大化 */
    toggleMaximize(): Promise<boolean>
    isMaximized(): Promise<boolean>
    /** 关闭窗口。有托盘（AppInfo.tray）时只是收进托盘，程序继续运行；没有托盘时等同于退出 */
    close(): Promise<void>
    /** 订阅最大化状态的变化（双击标题栏、Win + 方向键、拖到屏幕边缘也会触发）；返回取消订阅的函数 */
    onMaximized(listener: (maximized: boolean) => void): () => void
  }
}
