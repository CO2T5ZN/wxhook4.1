import { createApp } from 'vue'
import { createPinia } from 'pinia'
import ElementPlus from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import 'element-plus/dist/index.css'
import './styles/theme.css'
import './styles/app.css'
import App from './App.vue'
import { router } from './router'
import { setApiBase } from './api'
import { customFrame, trayEnabled } from './window'

// 网关端口以主进程为准（环境变量 WXHOOK_CLIENT_PORT 可改）：先问清楚再挂载界面
async function bootstrap(): Promise<void> {
  try {
    const info = await window.wxhook.app.info()
    setApiBase(`http://127.0.0.1:${info.serverPort}`)
    customFrame.value = info.frameless
    trayEnabled.value = info.tray
  } catch (e) {
    console.error('读取不到主进程信息，按默认端口 8765 访问网关', e)
  }
  createApp(App).use(createPinia()).use(router).use(ElementPlus, { locale: zhCn }).mount('#app')
}

void bootstrap()
