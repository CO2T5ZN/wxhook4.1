# -*- coding: utf-8 -*-
"""wxhook.automation — 服务端的自动化功能：自动回复（关键词 / AI）、定时消息、掉线通知、最近消息面板。

- store.py       持久化（logs/automation.db）：设置、关键词、定时任务与逐联系人结果
- recent.py      最近消息缓冲 + 消息面板的展示字段
- autoreply.py   自动回复的规则判定与发送
- ai.py          三种接口协议的大模型调用
- scheduler.py   定时任务：到点逐个联系人入队、回填结果
- notify.py      微信掉线检测与企微 / 钉钉 Webhook 通知
- engine.py      把上面几块跑在后台线程里（由 wxhook.server 的 lifespan 启停）
"""
