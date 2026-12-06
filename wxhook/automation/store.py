# -*- coding: utf-8 -*-
"""wxhook.automation.store — 自动化功能的持久化（logs/automation.db，SQLite，WAL）。

存四类数据：
  settings      设置，每类一行 JSON（自动回复 / AI / 软件设置）
  keywords      关键词回复规则（id 升序 = 添加顺序，命中时先添加的优先）
  tasks         定时任务（一次性）
  task_results  定时任务里每个联系人的发送结果（服务重启后据此续发）

接口线程和引擎线程共用同一个连接，访问统一走 self._lock。
校验也在这里做：不合法抛 ValueError，原因直接可以给界面看。
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time

from .ai import AI_FORMATS, DEFAULT_PROMPT
from .notify import CHANNELS, CHANNEL_NAMES, check_webhook_url

SCOPES = ("all", "group", "whitelist", "blacklist")
TASK_PENDING, TASK_RUNNING, TASK_DONE, TASK_FAILED, TASK_CANCELLED = "pending", "running", "done", "failed", "cancelled"
TASK_STATUSES = (TASK_PENDING, TASK_RUNNING, TASK_DONE, TASK_FAILED, TASK_CANCELLED)
RESULT_PENDING, RESULT_SENDING, RESULT_SENT, RESULT_FAILED, RESULT_SKIPPED = "pending", "sending", "sent", "failed", "skipped"
RESULT_TERMINAL = (RESULT_SENT, RESULT_FAILED, RESULT_SKIPPED)

DEFAULTS = {
    "autoreply": {"enabled": False, "scope": "all", "whitelist": [], "blacklist": [], "keyword_enabled": True},
    "ai": {"enabled": False, "base_url": "https://api.openai.com/v1", "format": "openai", "model": "gpt-4o-mini",
           "api_key": "", "prompt": DEFAULT_PROMPT},
    "app": {"auto_download": True, "offline_notify": False,
            "channels": {"wecom": False, "dingtalk": False}, "webhooks": {"wecom": "", "dingtalk": ""}},
}

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS keywords (id INTEGER PRIMARY KEY AUTOINCREMENT, keyword TEXT NOT NULL, "
    "reply TEXT NOT NULL, created_at REAL NOT NULL)",
    "CREATE TABLE IF NOT EXISTS tasks (id INTEGER PRIMARY KEY AUTOINCREMENT, run_at REAL NOT NULL, "
    "text TEXT NOT NULL DEFAULT '', image TEXT NOT NULL DEFAULT '', file TEXT NOT NULL DEFAULT '', "
    "contacts_json TEXT NOT NULL, status TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', "
    "created_at REAL NOT NULL, started_at REAL, finished_at REAL)",
    "CREATE TABLE IF NOT EXISTS task_results (task_id INTEGER NOT NULL, wxid TEXT NOT NULL, name TEXT NOT NULL, "
    "is_group INTEGER NOT NULL DEFAULT 0, state TEXT NOT NULL, parts_json TEXT NOT NULL DEFAULT '[]', "
    "error TEXT, done_at REAL, PRIMARY KEY (task_id, wxid))",
)


def _merge(base: dict, patch: dict) -> dict:
    """两层字典合并（设置里的 channels / webhooks 是嵌套一层的）。"""
    out = dict(base)
    for k, v in patch.items():
        out[k] = {**out[k], **v} if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def _ids(value, what: str) -> list:
    """名单 / 联系人：去空白、去重、保序。"""
    if not isinstance(value, (list, tuple)) or any(not isinstance(x, str) for x in value):
        raise ValueError("%s必须是字符串列表" % what)
    return list(dict.fromkeys(x.strip() for x in value if x.strip()))


class Store:
    def __init__(self, path: str, clock=time.time):
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.path = path
        self._clock = clock
        self._lock = threading.RLock()
        # isolation_level=None：每条语句自动提交。连接跨线程使用，访问都收在上面这把锁里
        self._conn = sqlite3.connect(path, timeout=5.0, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            for ddl in _SCHEMA:
                self._conn.execute(ddl)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ---- 设置 ----
    def get_setting(self, key: str) -> dict:
        """某一类设置的完整内容（库里存的叠加在默认值上）。"""
        with self._lock:
            row = self._conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return _merge(DEFAULTS[key], json.loads(row["value"])) if row else json.loads(json.dumps(DEFAULTS[key]))

    def _put(self, key: str, value: dict) -> dict:
        with self._lock:
            self._conn.execute("INSERT INTO settings (key, value) VALUES (?, ?) "
                               "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, json.dumps(value, ensure_ascii=False)))
        return dict(value)

    def update_autoreply(self, patch: dict) -> dict:
        """只改传进来的字段。scope：all 回复所有人 / group 回复所有群聊 / whitelist 只回复白名单 / blacklist 不回复黑名单。"""
        new = self.get_setting("autoreply")
        for f in ("enabled", "keyword_enabled"):
            if patch.get(f) is not None:
                new[f] = bool(patch[f])
        if patch.get("scope") is not None:
            if patch["scope"] not in SCOPES:
                raise ValueError("回复范围只能是 all / group / whitelist / blacklist")
            new["scope"] = patch["scope"]
        for f, what in (("whitelist", "白名单"), ("blacklist", "黑名单")):
            if patch.get(f) is not None:
                new[f] = _ids(patch[f], what)
        return self._put("autoreply", new)

    def update_ai(self, patch: dict) -> dict:
        """只改传进来的字段；api_key 不传（None）表示保持原值。开启前必须把地址、模型、Key 填齐。"""
        new = self.get_setting("ai")
        if patch.get("enabled") is not None:
            new["enabled"] = bool(patch["enabled"])
        for f in ("base_url", "model", "prompt", "api_key"):
            if patch.get(f) is not None:
                new[f] = str(patch[f]).strip()
        if patch.get("format") is not None:
            if patch["format"] not in AI_FORMATS:
                raise ValueError("消息格式只能是 openai / anthropic / gemini")
            new["format"] = patch["format"]
        if not new["prompt"]:
            new["prompt"] = DEFAULT_PROMPT
        if new["enabled"]:
            missing = [n for n, v in (("API Base URL", new["base_url"]), ("模型", new["model"]), ("API Key", new["api_key"])) if not v]
            if missing:
                raise ValueError("开启 AI 回复前请填写：" + "、".join(missing))
        return self._put("ai", new)

    def update_app(self, patch: dict) -> dict:
        """软件设置：自动下载图片、掉线通知开关、提醒方式与 Webhook 地址（都只改传进来的字段）。"""
        new = self.get_setting("app")
        for f in ("auto_download", "offline_notify"):
            if patch.get(f) is not None:
                new[f] = bool(patch[f])
        for f, what in (("channels", "提醒方式"), ("webhooks", "Webhook 地址")):
            if patch.get(f) is None:
                continue
            if not isinstance(patch[f], dict) or set(patch[f]) - set(CHANNELS):
                raise ValueError("%s只能是 %s" % (what, " / ".join(CHANNELS)))
            for ch, v in patch[f].items():
                new[f][ch] = check_webhook_url(ch, v) if f == "webhooks" else bool(v)
        for ch in CHANNELS:
            if new["channels"][ch] and not new["webhooks"][ch]:
                raise ValueError("请填写%s群机器人的 Webhook 地址" % CHANNEL_NAMES[ch])
        return self._put("app", new)

    # ---- 关键词 ----
    def _keyword(self, row) -> dict:
        return {"id": row["id"], "keyword": row["keyword"], "reply": row["reply"], "created_at": row["created_at"]}

    def get_keyword(self, kid) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM keywords WHERE id = ?", (kid,)).fetchone()
        return self._keyword(row) if row else None

    def list_keywords(self) -> list:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM keywords ORDER BY id").fetchall()
        return [self._keyword(r) for r in rows]

    def _find_keyword(self, keyword: str) -> dict | None:
        # 匹配时不区分大小写，所以同名判断也不区分大小写
        with self._lock:
            rows = self._conn.execute("SELECT * FROM keywords").fetchall()
        low = keyword.lower()
        return next((self._keyword(r) for r in rows if r["keyword"].lower() == low), None)

    @staticmethod
    def _clean_rule(keyword, reply) -> tuple:
        keyword, reply = str(keyword or "").strip(), str(reply or "").strip()
        if not keyword or not reply:
            raise ValueError("关键词和回复内容都不能为空")
        return keyword, reply

    def add_keyword(self, keyword: str, reply: str) -> dict:
        keyword, reply = self._clean_rule(keyword, reply)
        with self._lock:
            same = self._find_keyword(keyword)
            if same:
                raise ValueError("关键词“%s”已经存在" % same["keyword"])
            cur = self._conn.execute("INSERT INTO keywords (keyword, reply, created_at) VALUES (?, ?, ?)",
                                     (keyword, reply, self._clock()))
            return self.get_keyword(cur.lastrowid)

    def update_keyword(self, kid, keyword: str, reply: str) -> dict:
        keyword, reply = self._clean_rule(keyword, reply)
        with self._lock:
            if self.get_keyword(kid) is None:
                raise KeyError(kid)
            same = self._find_keyword(keyword)
            if same and same["id"] != kid:
                raise ValueError("关键词“%s”已经存在" % same["keyword"])
            self._conn.execute("UPDATE keywords SET keyword = ?, reply = ? WHERE id = ?", (keyword, reply, kid))
        return self.get_keyword(kid)

    def delete_keyword(self, kid) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM keywords WHERE id = ?", (kid,))
        return cur.rowcount > 0

    # ---- 定时任务 ----
    @staticmethod
    def _task(row, counts: dict | None = None) -> dict:
        return {"id": row["id"], "run_at": row["run_at"], "text": row["text"], "image": row["image"], "file": row["file"],
                "contacts": json.loads(row["contacts_json"]), "status": row["status"], "note": row["note"],
                "created_at": row["created_at"], "started_at": row["started_at"], "finished_at": row["finished_at"],
                "counts": counts or {"total": 0, "sent": 0, "failed": 0, "pending": 0}}

    @staticmethod
    def _result(row) -> dict:
        return {"wxid": row["wxid"], "name": row["name"], "is_group": bool(row["is_group"]), "state": row["state"],
                "parts": json.loads(row["parts_json"]), "error": row["error"], "done_at": row["done_at"]}

    def _counts(self, task_id=None) -> dict:
        sql, args = "SELECT task_id, state, COUNT(*) AS n FROM task_results", []
        if task_id is not None:
            sql += " WHERE task_id = ?"
            args.append(task_id)
        with self._lock:
            rows = self._conn.execute(sql + " GROUP BY task_id, state", args).fetchall()
        out = {}
        for r in rows:
            c = out.setdefault(r["task_id"], {"total": 0, "sent": 0, "failed": 0, "pending": 0})
            c["total"] += r["n"]
            c["sent" if r["state"] == RESULT_SENT else "failed" if r["state"] == RESULT_FAILED else "pending"] += r["n"]
        return out

    def create_task(self, run_at: float, text: str, image: str, file: str, contacts: list) -> dict:
        """contacts：[{"wxid", "name"}]。每个联系人先建一条待发送结果。"""
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO tasks (run_at, text, image, file, contacts_json, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (run_at, text or "", image or "", file or "", json.dumps(contacts, ensure_ascii=False), TASK_PENDING, self._clock()))
            tid = cur.lastrowid
            self._conn.executemany(
                "INSERT INTO task_results (task_id, wxid, name, is_group, state) VALUES (?, ?, ?, ?, ?)",
                [(tid, c["wxid"], c["name"], 1 if c["wxid"].endswith("@chatroom") else 0, RESULT_PENDING) for c in contacts])
        return self.get_task(tid)

    def due_tasks(self, now: float) -> list:
        """到点的待执行任务，早的在前（含服务没开时错过的，由调度器决定补发还是作废）。"""
        with self._lock:
            rows = self._conn.execute("SELECT * FROM tasks WHERE status = ? AND run_at <= ? ORDER BY run_at, id",
                                      (TASK_PENDING, now)).fetchall()
        return [self._task(r, self._counts(r["id"]).get(r["id"])) for r in rows]

    def get_task(self, task_id) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return self._task(row, self._counts(task_id).get(task_id)) if row else None

    def list_tasks(self, status: str | None = None, limit: int = 200) -> list:
        """定时时间从近到远。status 给了就只看那一种。"""
        with self._lock:
            if status:
                rows = self._conn.execute("SELECT * FROM tasks WHERE status = ? ORDER BY run_at DESC, id DESC LIMIT ?",
                                          (status, limit)).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM tasks ORDER BY run_at DESC, id DESC LIMIT ?", (limit,)).fetchall()
            counts = self._counts()
        return [self._task(r, counts.get(r["id"])) for r in rows]

    def set_task_status(self, task_id, status: str, note: str | None = None,
                        started_at: float | None = None, finished_at: float | None = None) -> None:
        sets, args = ["status = ?"], [status]
        for col, val in (("note", note), ("started_at", started_at), ("finished_at", finished_at)):
            if val is not None:
                sets.append("%s = ?" % col)
                args.append(val)
        with self._lock:
            self._conn.execute("UPDATE tasks SET %s WHERE id = ?" % ", ".join(sets), [*args, task_id])

    def get_result(self, task_id, wxid: str) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM task_results WHERE task_id = ? AND wxid = ?", (task_id, wxid)).fetchone()
        return self._result(row) if row else None

    def list_results(self, task_id) -> list:
        """按发送顺序（联系人加入任务时的顺序）。"""
        with self._lock:
            rows = self._conn.execute("SELECT * FROM task_results WHERE task_id = ?", (task_id,)).fetchall()
            task = self._conn.execute("SELECT contacts_json FROM tasks WHERE id = ?", (task_id,)).fetchone()
        by_id = {r["wxid"]: self._result(r) for r in rows}
        order = [c["wxid"] for c in json.loads(task[0])] if task else []
        return [by_id[w] for w in order if w in by_id] + [r for w, r in by_id.items() if w not in order]

    def set_result(self, task_id, wxid: str, state: str, error: str | None = None, done_at: float | None = None) -> None:
        with self._lock:
            self._conn.execute("UPDATE task_results SET state = ?, error = ?, done_at = ? WHERE task_id = ? AND wxid = ?",
                               (state, error, done_at, task_id, wxid))

    def skip_remaining(self, task_id, reason: str, done_at: float | None = None) -> int:
        """还没发完的联系人统一标记为未发送（任务取消 / 作废），返回条数。"""
        with self._lock:
            cur = self._conn.execute(
                "UPDATE task_results SET state = ?, error = ?, done_at = ? WHERE task_id = ? AND state IN (?, ?)",
                (RESULT_SKIPPED, reason, done_at, task_id, RESULT_PENDING, RESULT_SENDING))
        return cur.rowcount

    def append_part(self, task_id, wxid: str, kind: str, queue_id: str) -> None:
        """一条消息入队了：记下它的队列号，联系人进入发送中。"""
        with self._lock:
            row = self._conn.execute("SELECT parts_json FROM task_results WHERE task_id = ? AND wxid = ?",
                                     (task_id, wxid)).fetchone()
            parts = json.loads(row["parts_json"]) if row else []
            parts.append({"kind": kind, "id": queue_id, "state": "queued", "error": None})
            self._conn.execute("UPDATE task_results SET parts_json = ?, state = ? WHERE task_id = ? AND wxid = ?",
                               (json.dumps(parts, ensure_ascii=False), RESULT_SENDING, task_id, wxid))

    def set_part_state(self, task_id, wxid: str, index: int, state: str, error: str | None = None) -> None:
        with self._lock:
            row = self._conn.execute("SELECT parts_json FROM task_results WHERE task_id = ? AND wxid = ?",
                                     (task_id, wxid)).fetchone()
            parts = json.loads(row["parts_json"])
            parts[index].update(state=state, error=error)
            self._conn.execute("UPDATE task_results SET parts_json = ? WHERE task_id = ? AND wxid = ?",
                               (json.dumps(parts, ensure_ascii=False), task_id, wxid))


__all__ = ["Store", "DEFAULTS", "SCOPES", "TASK_STATUSES", "TASK_PENDING", "TASK_RUNNING", "TASK_DONE", "TASK_FAILED",
           "TASK_CANCELLED", "RESULT_PENDING", "RESULT_SENDING", "RESULT_SENT", "RESULT_FAILED", "RESULT_SKIPPED"]
