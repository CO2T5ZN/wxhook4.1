import { Menu, Tray, nativeImage } from 'electron'
import { join } from 'node:path'
import { trayMenuTemplate, type TrayActions } from './lifecycle'

/**
 * 程序图标的位图文件，由 scripts/make-icons.mjs 从同一张图样（src/shared/robot-icon.mjs）生成，要随代码一起在。
 * 编译产物在 <输出目录>/main/，图标在 client/build/（和 package.json 同级）。
 */
export const BUILD_DIR = join(__dirname, '..', '..', 'build')
/** 窗口图标：窗口左上角、任务栏、Alt + Tab 里显示的都是它 */
export const WINDOW_ICON = join(BUILD_DIR, 'icon.ico')

/**
 * 创建托盘图标，带上右键菜单（打开主界面 / 退出）和左键单击打开主界面。
 * 图标文件读不到时返回 null：没有托盘可收，关闭窗口就等于退出，所以调用方要按 null 处理。
 */
export function createTray(actions: TrayActions): Tray | null {
  try {
    // 同目录下的 tray-icon@1.5x / @2x / @3x / @4x 会按文件名一起加载，高分辨率屏幕上各取所需
    const image = nativeImage.createFromPath(join(BUILD_DIR, 'tray-icon.png'))
    if (image.isEmpty()) throw new Error(`读不到托盘图标：${join(BUILD_DIR, 'tray-icon.png')}`)
    const tray = new Tray(image)
    tray.setToolTip('wxhook 客户端')
    tray.setContextMenu(Menu.buildFromTemplate(trayMenuTemplate(actions)))
    tray.on('click', actions.show)
    return tray
  } catch (error) {
    console.error('托盘图标没有创建成功，关闭窗口将直接退出：', error)
    return null
  }
}
