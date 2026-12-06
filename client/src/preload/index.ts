import { contextBridge, ipcRenderer, type IpcRendererEvent } from 'electron'
import type { WxhookBridge } from '../shared/bridge'
import type { ProcsPush } from '../shared/types'

const invoke = <T>(channel: string, payload?: unknown): Promise<T> => ipcRenderer.invoke(channel, payload)

const subscribe = (channel: string, listener: (payload: unknown) => void): (() => void) => {
  const handler = (_event: IpcRendererEvent, payload: unknown): void => listener(payload)
  ipcRenderer.on(channel, handler)
  return () => {
    ipcRenderer.removeListener(channel, handler)
  }
}

const api: WxhookBridge = {
  app: {
    info: () => invoke('app:info'),
    quit: () => invoke('app:quit'),
    ackQuit: (id) => invoke<boolean>('app:quitAck', id),
    onRequestQuit: (listener) => subscribe('app:request-quit', (payload) => listener(Number(payload))),
    openExternal: (url) => invoke('app:openExternal', url)
  },
  env: {
    check: (exe) => invoke('env:check', { exe }),
    pickDir: () => invoke('env:pickDir')
  },
  settings: {
    get: () => invoke('settings:get'),
    set: (patch) => invoke('settings:set', patch)
  },
  procs: {
    snapshot: () => invoke('procs:snapshot'),
    detect: () => invoke('procs:detect'),
    startServer: () => invoke('procs:startServer'),
    replaceServer: () => invoke('procs:replaceServer'),
    startConnector: (options) => invoke('procs:startConnector', options),
    captureKeys: () => invoke('procs:captureKeys'),
    stop: (options) => invoke('procs:stop', options),
    onPush: (listener) => subscribe('procs:push', (payload) => listener(payload as ProcsPush))
  },
  dialog: {
    pickFile: (kind, title) => invoke('dialog:pickFile', { kind, title })
  },
  window: {
    minimize: () => invoke('window:minimize'),
    toggleMaximize: () => invoke<boolean>('window:toggleMaximize'),
    isMaximized: () => invoke<boolean>('window:isMaximized'),
    close: () => invoke('window:close'),
    onMaximized: (listener) => subscribe('window:maximized', (payload) => listener(Boolean(payload)))
  }
}

contextBridge.exposeInMainWorld('wxhook', api)
