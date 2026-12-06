import { ref } from 'vue'

/**
 * 窗口有没有系统标题栏。Windows / Linux 下为 false → 界面自己画最小化 / 最大化 / 关闭按钮，
 * 并在顶部留出可拖动的区域（-webkit-app-region: drag）。
 * 界面启动时由 main.ts 按 app.info().frameless 设置，在挂载之前就定下来。
 */
export const customFrame = ref(false)

/**
 * 关闭窗口时是不是收进托盘（AppInfo.tray）。有托盘时"关闭"按钮的提示要说明程序还会在后台运行。
 * 和 customFrame 一样，界面启动时由 main.ts 定下来。
 */
export const trayEnabled = ref(false)
