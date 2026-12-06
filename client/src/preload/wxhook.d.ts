import type { WxhookBridge } from '../shared/bridge'

/** 预加载脚本暴露到界面全局的对象（见 src/preload/index.ts）。 */
declare global {
  interface Window {
    wxhook: WxhookBridge
  }
}

export {}
