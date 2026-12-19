#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""配置与存储：SQLite（settings / subscribe / share_task）。"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

from .ai_subscriptions import subscription_identity
from .subscription_state import EpisodeStore

ROOT = Path(__file__).resolve().parent.parent
SECRETS = ROOT / ".secrets"
DATA = ROOT / "data"
DATA.mkdir(exist_ok=True)
DB_PATH = DATA / "cloudpilot.db"

_lock = threading.Lock()
_conn = sqlite3.connect(DB_PATH, check_same_thread=False)
_conn.row_factory = sqlite3.Row
_conn.execute("PRAGMA journal_mode=WAL")
_conn.create_function(
    "subscription_season", 3, lambda keyword, kind, season: subscription_identity(keyword, kind or "tv", season)[1],
    deterministic=True,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT
);
CREATE TABLE IF NOT EXISTS subscribe (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  keyword TEXT NOT NULL,
  cloud_types TEXT DEFAULT 'quark',
  include_words TEXT DEFAULT '',
  exclude_words TEXT DEFAULT '',
  interval_min INTEGER DEFAULT 360,
  auto_save INTEGER DEFAULT 1,
  save_dir TEXT DEFAULT '/影视/_待整理',
  enabled INTEGER DEFAULT 1,
  last_run REAL DEFAULT 0,
  new_count INTEGER DEFAULT 0,
  created REAL
);
CREATE TABLE IF NOT EXISTS share_task (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  subscribe_id INTEGER,
  url TEXT,
  pwd TEXT,
  title TEXT,
  source TEXT,
  status TEXT DEFAULT 'pending',
  errmsg TEXT,
  created REAL,
  finished REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_share_url ON share_task(url);
CREATE TABLE IF NOT EXISTS storage_mount (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  driver TEXT NOT NULL,
  mount_path TEXT NOT NULL UNIQUE,
  is_primary INTEGER DEFAULT 0,
  disabled INTEGER DEFAULT 0,
  sort_order INTEGER DEFAULT 0,
  movie_dir TEXT DEFAULT '/影视/电影',
  tv_dir TEXT DEFAULT '/影视/电视剧',
  cache_expiration INTEGER DEFAULT 30,
  order_by TEXT DEFAULT '',
  order_direction TEXT DEFAULT '',
  extract_folder TEXT DEFAULT '',
  remark TEXT DEFAULT '',
  addition TEXT DEFAULT '{}',
  status TEXT DEFAULT 'untested',
  status_error TEXT DEFAULT '',
  last_checked REAL DEFAULT 0,
  created REAL DEFAULT 0,
  updated REAL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT NOT NULL UNIQUE COLLATE NOCASE,
  display_name TEXT DEFAULT '',
  password_hash TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'user',
  enabled INTEGER NOT NULL DEFAULT 1,
  token_version INTEGER NOT NULL DEFAULT 1,
  created REAL NOT NULL DEFAULT 0,
  updated REAL NOT NULL DEFAULT 0,
  last_login REAL NOT NULL DEFAULT 0
);
"""

with _lock:
    _conn.executescript(SCHEMA)
    existing_cols = {
        r["name"] for r in _conn.execute("PRAGMA table_info(subscribe)").fetchall()
    }
    extra_cols = {
        "tmdb_id": "INTEGER DEFAULT 0",
        "media_type": "TEXT DEFAULT 'tv'",
        "season": "INTEGER DEFAULT -1",
        "year": "TEXT DEFAULT ''",
        "poster": "TEXT DEFAULT ''",
        "backdrop": "TEXT DEFAULT ''",
        "vote": "REAL DEFAULT 0",
        "overview": "TEXT DEFAULT ''",
        "best_title": "TEXT DEFAULT ''",
        "best_url": "TEXT DEFAULT ''",
        "transfer_status": "TEXT DEFAULT ''",
        "transfer_error": "TEXT DEFAULT ''",
        "transfer_progress": "TEXT DEFAULT ''",
        "retry_at": "REAL DEFAULT 0",
        "run_token": "TEXT DEFAULT ''",
        "run_until": "REAL DEFAULT 0",
        "storage_id": "TEXT DEFAULT ''",
    }
    for col, col_def in extra_cols.items():
        if col not in existing_cols:
            _conn.execute(f"ALTER TABLE subscribe ADD COLUMN {col} {col_def}")
    _conn.commit()

episodes = EpisodeStore(_conn, _lock)


def _backfill_subscription_history() -> None:
    with _lock, _conn:
        _conn.execute("""
            WITH confirmed AS (
                SELECT e.subscribe_id, e.season, e.episode_number, s.keyword AS title,
                       s.save_dir AS save_dir,
                       json_extract(e.value, '$.file_id') AS file_id,
                       COALESCE(json_extract(e.value, '$.file_name'), '') AS filename,
                       COALESCE(json_extract(e.value, '$.original_name'), json_extract(e.value, '$.file_name'), '') AS original_name,
                       COALESCE(json_extract(e.value, '$.source_title'), '') AS source_title,
                       COALESCE(json_extract(e.value, '$.source_url'), '') AS url,
                       COALESCE(json_extract(e.value, '$.resolution'), 0) AS resolution,
                       COALESCE(json_extract(e.value, '$.updated'), s.last_run, s.created, 0) AS updated
                FROM subscription_episode AS e
                JOIN subscribe AS s ON s.id = e.subscribe_id
                WHERE json_extract(e.value, '$.state') = 'saved'
            )
            INSERT INTO subscription_history (
                subscribe_id, season, episode_number, file_id, title, filename, url, status, created,
                source_title, original_name, target_path, resolution, action
            )
            SELECT c.subscribe_id, c.season, c.episode_number, c.file_id, c.title, c.filename, c.url,
                   CASE WHEN c.url = '' THEN 'existing' ELSE 'success' END,
                   CASE WHEN c.url = '' THEN
                       MAX(c.updated) OVER (PARTITION BY c.subscribe_id, c.season, c.url)
                       ELSE c.updated END,
                   c.source_title,
                   c.original_name,
                   CASE WHEN COALESCE(c.save_dir, '') <> '' THEN rtrim(c.save_dir, '/') || '/' || c.filename ELSE '' END,
                   CAST(COALESCE(c.resolution, 0) AS INTEGER),
                   CASE WHEN c.url = '' THEN 'existing' ELSE 'new' END
            FROM confirmed AS c
            WHERE c.file_id <> '' AND NOT EXISTS (
                SELECT 1 FROM share_task AS t WHERE t.subscribe_id = c.subscribe_id
                  AND t.url = c.url AND t.status = 'success' AND t.errmsg = '已确认入库：' || c.filename
            )
            ON CONFLICT(subscribe_id, season, episode_number, file_id) DO NOTHING
        """)


_backfill_subscription_history()

SUBSCRIPTION_LEASE = 180
_PRIVATE_SUBSCRIPTION_FIELDS = {"retry_at", "run_token", "run_until"}

DEFAULTS: dict[str, Any] = {
    "openlist_url": os.environ.get("OPENLIST_URL", "http://127.0.0.1:5244"),
    "openlist_user": os.environ.get("OPENLIST_USER", "admin"),
    "openlist_pass": os.environ.get("OPENLIST_PASS", ""),
    "library_root": os.environ.get("LIBRARY_ROOT", "/夸克网盘/影视"),
    "pansou_url": os.environ.get("PANSOU_URL", "http://127.0.0.1:8888"),
    "quark_uid": "",
    "tmdb_api_key": os.environ.get("TMDB_API_KEY", ""),
    "movie_rename": "{{title}} ({{year}})/{{title}} ({{year}})",
    "tv_rename": "{{title}} ({{year}})/Season {{season}}/{{title}} - S{{episode}}",
    "admin_user": os.environ.get("CP_USER", "admin"),
    "admin_pass": os.environ.get("CP_PASS", "cloudpilot"),
    "secret": os.environ.get("CP_SECRET", "cloudpilot-secret-change-me"),
    "api_key": os.environ.get("CP_API_KEY", ""),
}


def get_setting(key: str, default: Any = None) -> Any:
    with _lock:
        row = _conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    if row is None:
        return DEFAULTS.get(key, default)
    try:
        return json.loads(row["value"])
    except Exception:
        return row["value"]


def set_setting(key: str, value: Any) -> None:
    with _lock:
        _conn.execute("INSERT INTO settings(key,value) VALUES(?,?) "
                      "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                      (key, json.dumps(value, ensure_ascii=False)))
        _conn.commit()


def signing_secret() -> str:
    configured = get_setting("secret")
    if configured and configured not in ("cloudpilot-secret-change-me", "change-me-please"):
        return str(configured)
    with _lock, _conn:
        saved = _conn.execute("SELECT value FROM settings WHERE key='generated_signing_secret'").fetchone()
        if saved is None:
            _conn.execute(
                "INSERT OR IGNORE INTO settings(key,value) VALUES('generated_signing_secret',?)",
                (json.dumps(secrets.token_urlsafe(32)),),
            )
            saved = _conn.execute("SELECT value FROM settings WHERE key='generated_signing_secret'").fetchone()
        return json.loads(saved[0])


def quark_cookie() -> str:
    """Cookie 优先取 DB（页面可更新），其次取 .secrets 里的文件。"""
    val = get_setting("quark_cookie", "")
    if val:
        return str(val)
    f = SECRETS / "quark_cookie.txt"
    return f.read_text("utf-8").strip() if f.exists() else ""


def save_quark_cookie(cookie: str) -> None:
    set_setting("quark_cookie", cookie.strip())
    try:
        (SECRETS / "quark_cookie.txt").write_text(cookie.strip(), "utf-8")
        os.chmod(SECRETS / "quark_cookie.txt", 0o600)
    except Exception:
        pass


# ---------------------------------------------------------------- 订阅 / 历史

def saved_subscription_files() -> list[sqlite3.Row]:
    with _lock:
        return _conn.execute("""
            SELECT s.save_dir, COALESCE(s.storage_id, '') AS storage_id,
                   json_extract(e.value, '$.file_name') AS file_name,
                   json_extract(e.value, '$.file_id') AS file_id
            FROM subscription_episode e JOIN subscribe s ON s.id = e.subscribe_id
            WHERE COALESCE(json_extract(e.value, '$.file_id'), '') <> ''
        """).fetchall()


def add_subscribe(keyword: str, **kw: Any) -> int:
    fields = {
        "keyword": keyword,
        "cloud_types": kw.get("cloud_types", "quark"),
        "include_words": kw.get("include_words", ""),
        "exclude_words": kw.get("exclude_words", ""),
        "interval_min": int(kw.get("interval_min", 360)),
        "auto_save": int(kw.get("auto_save", 1)),
        "save_dir": kw.get("save_dir", "/影视/_待整理"),
        "enabled": int(kw.get("enabled", 1)),
        "tmdb_id": int(kw.get("tmdb_id") or 0),
        "media_type": str(kw.get("media_type") or "tv"),
        "season": int(kw.get("season") if kw.get("season") is not None else -1),
        "year": str(kw.get("year") or ""),
        "poster": str(kw.get("poster") or ""),
        "backdrop": str(kw.get("backdrop") or ""),
        "vote": float(kw.get("vote") or 0),
        "overview": str(kw.get("overview") or ""),
        "best_title": str(kw.get("best_title") or ""),
        "best_url": str(kw.get("best_url") or ""),
        "transfer_status": str(kw.get("transfer_status") or ""),
        "storage_id": str(kw.get("storage_id") or ""),
        "created": time.time(),
    }
    cols = ",".join(fields)
    ph = ",".join("?" * len(fields))
    with _lock:
        cur = _conn.execute(f"INSERT INTO subscribe({cols}) VALUES({ph})", list(fields.values()))
        _conn.commit()
        return int(cur.lastrowid)


_SUBSCRIPTION_SELECT = """
    SELECT s.*, (
        SELECT json_object(
            'tracked', COUNT(*),
            'expected', COUNT(*) FILTER (WHERE scheduled),
            'saved', COUNT(*) FILTER (WHERE saved),
            'scheduled_saved', COUNT(*) FILTER (WHERE scheduled AND saved),
            'watermarked', COUNT(*) FILTER (WHERE saved AND watermark = 'watermarked'),
            'scheduled_watermarked', COUNT(*) FILTER (WHERE scheduled AND saved AND watermark = 'watermarked')
        )
        FROM (
            SELECT (
                COALESCE(json_extract(e.value, '$.air_date'), '') <> '' OR
                COALESCE(json_extract(e.value, '$.title'), '') <> ''
            ) AS scheduled,
            json_extract(e.value, '$.state') = 'saved' AND
                COALESCE(json_extract(e.value, '$.file_id'), '') <> '' AS saved,
            json_extract(e.value, '$.watermark') AS watermark
            FROM subscription_episode AS e
            WHERE e.subscribe_id = s.id
                AND e.season = subscription_season(s.keyword, s.media_type, s.season)
        )
    ) AS episode_counts
    FROM subscribe AS s
"""


def list_subscribe() -> list[dict[str, Any]]:
    with _lock:
        rows = _conn.execute(f"{_SUBSCRIPTION_SELECT} ORDER BY s.id DESC").fetchall()
    return [_public_subscription(row) for row in rows]


def subscription_result(status: str, error: str, saved: int, expected: int | None) -> tuple[str, str]:
    if status in ("queued", "running"):
        return status, error
    if expected and saved == expected:
        return "success", ""
    if expected and 0 < saved < expected and status == "success":
        return "partial", error
    if saved and status in ("pending", "ai_unavailable"):
        return "partial", error
    return status, error


def _public_subscription(row: sqlite3.Row) -> dict[str, Any]:
    counts = json.loads(row["episode_counts"])
    expected = counts["expected"] or None
    saved = counts["scheduled_saved"] if expected else counts["saved"]
    status, error = subscription_result(row["transfer_status"] or "", row["transfer_error"] or "", saved, expected)
    return {
        **{key: row[key] for key in row.keys() if key not in _PRIVATE_SUBSCRIPTION_FIELDS},
        "recovering": bool(row["retry_at"]),
        "transfer_status": status,
        "transfer_error": error,
        "transfer_progress": json.loads(row["transfer_progress"] or "null") if status == "running" else None,
        "episode_counts": {
            "saved": saved if counts["tracked"] or status != "success" else row["new_count"],
            "expected": expected,
            "watermarked": counts["scheduled_watermarked"] if expected else counts["watermarked"],
        },
    }


def get_subscribe(sid: int) -> dict[str, Any] | None:
    with _lock:
        row = _conn.execute(f"{_SUBSCRIPTION_SELECT} WHERE s.id=?", (sid,)).fetchone()
    return _public_subscription(row) if row else None


def update_subscribe(sid: int, **kw: Any) -> None:
    if not kw:
        return
    sets = ",".join(f"{k}=?" for k in kw)
    with _lock:
        _conn.execute(f"UPDATE subscribe SET {sets} WHERE id=?", [*kw.values(), sid])
        _conn.commit()


def delete_subscribe(sid: int) -> None:
    with _lock, _conn:
        _conn.execute("DELETE FROM subscribe WHERE id=?", (sid,))
        _conn.execute("DELETE FROM subscription_episode WHERE subscribe_id=?", (sid,))


def retarget_subscribe(sid: int, changes: dict[str, Any]) -> bool:
    fields = {**changes, "new_count": 0, "best_title": "", "best_url": "", "last_run": 0,
              "retry_at": 0, "transfer_error": "", "transfer_status": "", "transfer_progress": "",
              "run_token": "", "run_until": 0}
    sets = ",".join(f"{key}=?" for key in fields)
    with _lock, _conn:
        updated = _conn.execute(
            f"UPDATE subscribe SET {sets} WHERE id=? AND COALESCE(run_until, 0)<=?",
            (*fields.values(), sid, time.time()),
        ).rowcount
        if updated:
            _conn.execute("DELETE FROM subscription_episode WHERE subscribe_id=?", (sid,))
    return bool(updated)


def queue_subscribe(sid: int) -> str | None:
    with _lock, _conn:
        _conn.execute("BEGIN IMMEDIATE")
        row = _conn.execute("SELECT transfer_status, run_until FROM subscribe WHERE id=?", (sid,)).fetchone()
        if row is None:
            return None
        if row["transfer_status"] == "running" and row["run_until"] > time.time():
            return "running"
        _conn.execute(
            "UPDATE subscribe SET transfer_status='queued', transfer_error='', transfer_progress='', "
            "run_until=0, run_token='' WHERE id=?",
            (sid,),
        )
    return "queued"


def claim_subscribe() -> dict[str, Any] | None:
    now = time.time()
    with _lock, _conn:
        _conn.execute("BEGIN IMMEDIATE")
        row = _conn.execute("""
            SELECT * FROM subscribe
            WHERE COALESCE(run_until, 0) <= :now
                AND (
                    transfer_status IN ('queued', 'running')
                    OR (retry_at > 0 AND retry_at <= :now)
                    OR (enabled AND COALESCE(last_run, 0) + interval_min * 60 <= :now)
                )
            ORDER BY CASE WHEN transfer_status='queued' THEN 0
                          WHEN retry_at > 0 AND retry_at <= :now THEN 1 ELSE 2 END,
                     last_run, id
            LIMIT 1
        """, {"now": now}).fetchone()
        if row is None:
            return None
        job = dict(row)
        recovery_only = (
            row["transfer_status"] not in ("queued", "running")
            and 0 < row["retry_at"] <= now
            and (not row["enabled"] or (row["last_run"] or 0) + row["interval_min"] * 60 > now)
        )
        token = uuid4().hex
        _conn.execute("""
            UPDATE subscribe SET transfer_status='running', transfer_error='', transfer_progress='', run_token=?,
                run_until=?, last_run=? WHERE id=?
        """, (token, now + SUBSCRIPTION_LEASE, row["last_run"] if recovery_only else now, row["id"]))
        return {**job, "run_token": token, "recovery_only": recovery_only}


def renew_subscribe(sid: int, token: str) -> bool:
    now = time.time()
    with _lock, _conn:
        return bool(_conn.execute(
            "UPDATE subscribe SET run_until=? WHERE id=? AND run_token=? AND run_until>?",
            (now + SUBSCRIPTION_LEASE, sid, token, now),
        ).rowcount)


def owns_subscribe(sid: int, token: str) -> bool:
    with _lock:
        return _conn.execute(
            "SELECT 1 FROM subscribe WHERE id=? AND run_token=? AND run_until>?",
            (sid, token, time.time()),
        ).fetchone() is not None


def update_subscribe_progress(
    sid: int, token: str, stage: str, completed: int | None, total: int | None,
) -> None:
    progress = json.dumps({"stage": stage, "completed": completed, "total": total})
    with _lock, _conn:
        _conn.execute(
            "UPDATE subscribe SET transfer_progress=? WHERE id=? AND run_token=? AND run_until>?",
            (progress, sid, token, time.time()),
        )


def release_subscribe(sid: int, token: str) -> None:
    with _lock, _conn:
        _conn.execute(
            "UPDATE subscribe SET run_until=0, run_token='', transfer_progress='' WHERE id=? AND run_token=?",
            (sid, token),
        )


def finish_subscribe(sid: int, token: str, status: str, **changes: Any) -> None:
    fields = {"transfer_status": status, "transfer_progress": "", "run_token": "", "run_until": 0, **changes}
    sets = ",".join(f"{key}=?" for key in fields)
    with _lock, _conn:
        _conn.execute(f"UPDATE subscribe SET {sets} WHERE id=? AND run_token=?", (*fields.values(), sid, token))


def add_task(url: str, pwd: str, title: str, source: str, subscribe_id: int | None = None) -> int | None:
    """同一分享链接只转存一次；已存在则返回 None。"""
    with _lock:
        try:
            cur = _conn.execute(
                "INSERT INTO share_task(url,pwd,title,source,subscribe_id,status,created) "
                "SELECT ?,?,?,?,?,'pending',? WHERE NOT EXISTS ("
                "SELECT 1 FROM subscription_history WHERE url=? AND status='success')",
                (url, pwd or "", title or "", source or "", subscribe_id, time.time(), url))
            _conn.commit()
            return int(cur.lastrowid) if cur.rowcount else None
        except sqlite3.IntegrityError:
            return None


def update_task(tid: int, status: str, errmsg: str = "") -> None:
    with _lock:
        _conn.execute("UPDATE share_task SET status=?,errmsg=?,finished=? WHERE id=?",
                      (status, errmsg, time.time(), tid))
        _conn.commit()


def _format_history_errmsg(row: dict[str, Any]) -> str:
    if row["status"] != "success" or row["id"] >= 0:
        return row["errmsg"] or ""
    parts: list[str] = []
    source_title = (row.get("source_title") or "").strip()
    original_name = (row.get("original_name") or "").strip()
    filename = (row.get("filename") or "").strip()
    target_path = (row.get("target_path") or "").strip()
    if source_title:
        parts.append(f"来源：{source_title}")
    if original_name and filename and original_name != filename:
        parts.append(f"原名：{original_name} → 改名：{filename}")
    elif filename:
        parts.append(f"文件：{filename}")
    if target_path:
        parts.append(f"路径：{target_path}")
    return " | ".join(parts) if parts else f"已确认入库：{filename}"


def list_tasks(limit: int = 100, *, include_existing: bool = False) -> list[dict[str, Any]]:
    with _lock:
        rows = _conn.execute("""
            SELECT id, subscribe_id, url, pwd, title, source, status, errmsg, created, finished,
                   '' AS source_title, '' AS original_name, '' AS filename, '' AS target_path,
                   0 AS resolution, '' AS action
            FROM share_task
            UNION ALL
            SELECT -id, subscribe_id, url, '',
                   title || CASE WHEN season >= 0 THEN printf(' S%02dE%02d', season, episode_number)
                                 ELSE '' END,
                   'subscribe', status, '已确认入库：' || filename, created, created,
                   COALESCE(source_title, ''), COALESCE(original_name, ''), filename,
                   COALESCE(target_path, ''), COALESCE(resolution, 0), COALESCE(action, '')
            FROM subscription_history WHERE status = 'success'
            UNION ALL
            SELECT -MIN(id), subscribe_id, '', '', title,
                   'subscribe', 'existing',
                   '目标目录已有 ' || COUNT(*) || CASE WHEN season >= 0 THEN ' 集' ELSE ' 个文件' END,
                   created, created,
                   '', '', '', '', 0, 'existing'
            FROM subscription_history WHERE status = 'existing' AND ?
            GROUP BY subscribe_id, season, title, created
            ORDER BY created DESC, id DESC
            LIMIT ?
        """, (include_existing, limit)).fetchall()
    out = []
    for r in rows:
        item = dict(r)
        item["errmsg"] = _format_history_errmsg(item)
        out.append(item)
    return out


def task_exists(url: str) -> bool:
    with _lock:
        row = _conn.execute("""
            SELECT 1 FROM share_task WHERE url=?
            UNION ALL
            SELECT 1 FROM subscription_history WHERE url=? AND status='success'
            LIMIT 1
        """, (url, url)).fetchone()
    return row is not None


# ---------------------------------------------------------------- 原生网盘挂载 (storage_mount)

def _rebalance_primary_locked() -> None:
    """Ensure exactly one enabled storage is primary when at least one enabled storage exists."""
    enabled = _conn.execute(
        "SELECT id, is_primary FROM storage_mount WHERE disabled=0 ORDER BY sort_order ASC, created ASC, id ASC"
    ).fetchall()
    if not enabled:
        _conn.execute("UPDATE storage_mount SET is_primary=0 WHERE is_primary=1")
        return
    primaries = [row["id"] for row in enabled if row["is_primary"]]
    if len(primaries) == 1:
        _conn.execute("UPDATE storage_mount SET is_primary=0 WHERE disabled=1 AND is_primary=1")
        return
    chosen = primaries[0] if primaries else enabled[0]["id"]
    _conn.execute("UPDATE storage_mount SET is_primary=CASE WHEN id=? THEN 1 ELSE 0 END", (chosen,))


def list_storages() -> list[dict[str, Any]]:
    with _lock:
        rows = _conn.execute(
            "SELECT * FROM storage_mount ORDER BY is_primary DESC, sort_order ASC, created ASC, id ASC"
        ).fetchall()
    return [dict(r) for r in rows]


def get_storage(storage_id: str) -> dict[str, Any] | None:
    with _lock:
        row = _conn.execute("SELECT * FROM storage_mount WHERE id=?", (storage_id,)).fetchone()
    return dict(row) if row else None


def add_storage(
    *,
    name: str,
    driver: str,
    mount_path: str,
    addition: dict[str, Any],
    movie_dir: str = "/影视/电影",
    tv_dir: str = "/影视/电视剧",
    is_primary: bool = False,
    disabled: bool = False,
    sort_order: int = 0,
    cache_expiration: int = 30,
    order_by: str = "",
    order_direction: str = "",
    extract_folder: str = "",
    remark: str = "",
    storage_id: str | None = None,
) -> dict[str, Any]:
    sid = storage_id or uuid4().hex
    now = time.time()
    want_primary = 1 if (is_primary and not disabled) else 0
    with _lock, _conn:
        if want_primary:
            _conn.execute("UPDATE storage_mount SET is_primary=0")
        _conn.execute(
            """
            INSERT INTO storage_mount (
                id, name, driver, mount_path, is_primary, disabled, sort_order,
                movie_dir, tv_dir, cache_expiration, order_by, order_direction,
                extract_folder, remark, addition, status, status_error, last_checked, created, updated
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'untested', '', 0, ?, ?)
            """,
            (
                sid, name, driver, mount_path, want_primary, 1 if disabled else 0, int(sort_order),
                movie_dir, tv_dir, int(cache_expiration), order_by, order_direction,
                extract_folder, remark, json.dumps(addition, ensure_ascii=False), now, now,
            ),
        )
        _rebalance_primary_locked()
        row = _conn.execute("SELECT * FROM storage_mount WHERE id=?", (sid,)).fetchone()
    return dict(row)


def update_storage(storage_id: str, **changes: Any) -> dict[str, Any] | None:
    allowed = {
        "name", "driver", "mount_path", "is_primary", "disabled", "sort_order",
        "movie_dir", "tv_dir", "cache_expiration", "order_by", "order_direction",
        "extract_folder", "remark", "addition", "status", "status_error", "last_checked",
    }
    fields: dict[str, Any] = {}
    for k, v in changes.items():
        if k not in allowed:
            continue
        if k == "addition" and isinstance(v, dict):
            fields[k] = json.dumps(v, ensure_ascii=False)
        elif k in ("is_primary", "disabled"):
            fields[k] = 1 if v else 0
        else:
            fields[k] = v
    if not fields:
        return get_storage(storage_id)
    fields["updated"] = time.time()
    with _lock, _conn:
        existing = _conn.execute("SELECT * FROM storage_mount WHERE id=?", (storage_id,)).fetchone()
        if existing is None:
            return None
        will_disable = fields.get("disabled", existing["disabled"])
        if fields.get("is_primary") and not will_disable:
            _conn.execute("UPDATE storage_mount SET is_primary=0 WHERE id<>?", (storage_id,))
        elif will_disable:
            fields["is_primary"] = 0
        sets = ",".join(f"{k}=?" for k in fields)
        _conn.execute(f"UPDATE storage_mount SET {sets} WHERE id=?", [*fields.values(), storage_id])
        _rebalance_primary_locked()
        row = _conn.execute("SELECT * FROM storage_mount WHERE id=?", (storage_id,)).fetchone()
    return dict(row) if row else None


def delete_storage(storage_id: str) -> bool:
    with _lock, _conn:
        cur = _conn.execute("DELETE FROM storage_mount WHERE id=?", (storage_id,))
        if cur.rowcount:
            _rebalance_primary_locked()
            return True
    return False


def set_primary_storage(storage_id: str) -> dict[str, Any] | None:
    with _lock, _conn:
        row = _conn.execute("SELECT * FROM storage_mount WHERE id=?", (storage_id,)).fetchone()
        if row is None:
            return None
        _conn.execute("UPDATE storage_mount SET is_primary=0")
        _conn.execute(
            "UPDATE storage_mount SET is_primary=1, disabled=0, updated=? WHERE id=?",
            (time.time(), storage_id),
        )
        updated = _conn.execute("SELECT * FROM storage_mount WHERE id=?", (storage_id,)).fetchone()
    return dict(updated) if updated else None


def update_storage_status(storage_id: str, status: str, error: str = "", checked_at: float | None = None) -> None:
    ts = time.time() if checked_at is None else checked_at
    with _lock, _conn:
        _conn.execute(
            "UPDATE storage_mount SET status=?, status_error=?, last_checked=? WHERE id=?",
            (status, error or "", ts, storage_id),
        )


def ensure_initial_storage_migration() -> None:
    """One-time migration of legacy quark_cookie into a primary native Quark mount on file-backed DBs."""
    with _lock:
        try:
            db_file = _conn.execute("PRAGMA database_list").fetchone()[2]
        except Exception:
            db_file = ""
        if not db_file:
            return
        if _conn.execute("SELECT 1 FROM storage_mount LIMIT 1").fetchone():
            return
    if get_setting("storages_migrated"):
        return
    cookie = quark_cookie()
    if cookie:
        lib_root = "/" + str(get_setting("library_root") or "/夸克网盘/影视").strip("/")
        parts = [seg for seg in lib_root.split("/") if seg]
        if len(parts) >= 2:
            mount_path = f"/{parts[0]}"
            media_base = "/" + "/".join(parts[1:])
        else:
            mount_path = "/夸克网盘"
            media_base = "/影视"
        add_storage(
            name="夸克网盘",
            driver="quark",
            mount_path=mount_path,
            addition={"cookie": cookie, "root_folder_id": "0"},
            movie_dir=f"{media_base.rstrip('/')}/电影",
            tv_dir=f"{media_base.rstrip('/')}/电视剧",
            is_primary=True,
            remark="从历史夸克 Cookie 自动迁移",
        )
    set_setting("storages_migrated", True)


# ---------------------------------------------------------------- 用户与认证

_PASSWORD_ITERATIONS = 260_000
_USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{1,31}$")


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PASSWORD_ITERATIONS)
    return f"pbkdf2_sha256${_PASSWORD_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        scheme, iter_s, salt_hex, digest_hex = str(stored_hash).split("$")
        if scheme != "pbkdf2_sha256":
            return False
        iterations = int(iter_s)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
    except Exception:
        return False
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(actual, expected)


def validate_username(username: str) -> str:
    clean = str(username or "").strip()
    if not _USERNAME_RE.match(clean):
        raise ValueError("用户名需为 2-32 位，以字母或数字开头，仅支持字母、数字、下划线、点或短横线")
    return clean


def validate_password(password: str) -> str:
    pw = str(password or "")
    if len(pw) < 6 or len(pw) > 128:
        raise ValueError("密码长度需在 6 到 128 个字符之间")
    return pw


def validate_role(role: str) -> str:
    clean = str(role or "user").strip().lower()
    if clean not in ("admin", "user"):
        raise ValueError("角色仅支持 admin 或 user")
    return clean


def _public_user(row: sqlite3.Row) -> dict[str, Any]:
    role = str(row["role"] or "user")
    return {
        "id": int(row["id"]),
        "username": str(row["username"]),
        "display_name": str(row["display_name"] or ""),
        "role": role,
        "super_user": role == "admin",
        "enabled": bool(row["enabled"]),
        "token_version": int(row["token_version"] or 1),
        "created": float(row["created"] or 0),
        "updated": float(row["updated"] or 0),
        "last_login": float(row["last_login"] or 0),
    }


def _ensure_initial_admin_locked() -> None:
    if _conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
        return
    # Read initial credentials directly without nested lock acquisition
    def _setting_unlocked(key: str) -> str:
        r = _conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        if r is None:
            return str(DEFAULTS.get(key, ""))
        try:
            return str(json.loads(r["value"]))
        except Exception:
            return str(r["value"])

    raw_user = _setting_unlocked("admin_user").strip() or "admin"
    raw_pass = _setting_unlocked("admin_pass") or "cloudpilot"
    now = time.time()
    _conn.execute(
        """INSERT INTO users(username, display_name, password_hash, role, enabled, token_version, created, updated, last_login)
           VALUES(?, ?, ?, 'admin', 1, 1, ?, ?, 0)""",
        (raw_user, "管理员", hash_password(raw_pass), now, now),
    )


def ensure_initial_admin() -> dict[str, Any]:
    with _lock, _conn:
        _ensure_initial_admin_locked()
        row = _conn.execute(
            "SELECT * FROM users WHERE role='admin' AND enabled=1 ORDER BY id ASC LIMIT 1"
        ).fetchone()
        if row is None:
            row = _conn.execute("SELECT * FROM users ORDER BY id ASC LIMIT 1").fetchone()
    return _public_user(row)


def list_users() -> list[dict[str, Any]]:
    with _lock, _conn:
        _ensure_initial_admin_locked()
        rows = _conn.execute(
            "SELECT * FROM users ORDER BY CASE WHEN role='admin' THEN 0 ELSE 1 END, id ASC"
        ).fetchall()
    return [_public_user(r) for r in rows]


def get_user(user_id: int) -> dict[str, Any] | None:
    with _lock, _conn:
        _ensure_initial_admin_locked()
        row = _conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    return _public_user(row) if row else None


def get_user_by_username(username: str) -> dict[str, Any] | None:
    clean = str(username or "").strip()
    if not clean:
        return None
    with _lock, _conn:
        _ensure_initial_admin_locked()
        row = _conn.execute("SELECT * FROM users WHERE username=?", (clean,)).fetchone()
    return _public_user(row) if row else None


def authenticate_user(username: str, password: str) -> tuple[dict[str, Any] | None, str]:
    clean = str(username or "").strip()
    if not clean or not password:
        return None, "用户名或密码错误"
    with _lock, _conn:
        _ensure_initial_admin_locked()
        row = _conn.execute("SELECT * FROM users WHERE username=?", (clean,)).fetchone()
        if row is None or not verify_password(password, str(row["password_hash"])):
            return None, "用户名或密码错误"
        if not row["enabled"]:
            return None, "该账号已被禁用，请联系管理员"
        now = time.time()
        _conn.execute("UPDATE users SET last_login=? WHERE id=?", (now, row["id"]))
        updated = _conn.execute("SELECT * FROM users WHERE id=?", (row["id"],)).fetchone()
    return _public_user(updated), ""


def create_user(
    username: str,
    password: str,
    *,
    display_name: str = "",
    role: str = "user",
    enabled: bool = True,
) -> dict[str, Any]:
    clean_user = validate_username(username)
    clean_pass = validate_password(password)
    clean_role = validate_role(role)
    clean_name = str(display_name or "").strip()[:64]
    now = time.time()
    pw_hash = hash_password(clean_pass)
    with _lock, _conn:
        _ensure_initial_admin_locked()
        try:
            cur = _conn.execute(
                """INSERT INTO users(username, display_name, password_hash, role, enabled, token_version, created, updated, last_login)
                   VALUES(?, ?, ?, ?, ?, 1, ?, ?, 0)""",
                (clean_user, clean_name, pw_hash, clean_role, 1 if enabled else 0, now, now),
            )
        except sqlite3.IntegrityError:
            raise ValueError("用户名已存在") from None
        row = _conn.execute("SELECT * FROM users WHERE id=?", (cur.lastrowid,)).fetchone()
    return _public_user(row)


def update_user(
    user_id: int,
    *,
    username: str | None = None,
    display_name: str | None = None,
    role: str | None = None,
    enabled: bool | None = None,
    actor_id: int | None = None,
) -> dict[str, Any] | None:
    with _lock, _conn:
        _ensure_initial_admin_locked()
        row = _conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if row is None:
            return None

        new_username = validate_username(username) if username is not None else str(row["username"])
        new_display = str(display_name).strip()[:64] if display_name is not None else str(row["display_name"] or "")
        new_role = validate_role(role) if role is not None else str(row["role"])
        new_enabled = bool(enabled) if enabled is not None else bool(row["enabled"])

        if actor_id is not None and int(row["id"]) == int(actor_id) and not new_enabled:
            raise ValueError("不能禁用当前登录的账号")

        was_active_admin = str(row["role"]) == "admin" and bool(row["enabled"])
        will_be_active_admin = new_role == "admin" and new_enabled
        if was_active_admin and not will_be_active_admin:
            other_admins = _conn.execute(
                "SELECT COUNT(*) FROM users WHERE role='admin' AND enabled=1 AND id<>?",
                (user_id,),
            ).fetchone()[0]
            if other_admins == 0:
                raise ValueError("系统至少需要保留一名启用状态的管理员")

        bump_token = (new_username != str(row["username"])) or (bool(row["enabled"]) and not new_enabled)
        new_ver = int(row["token_version"] or 1) + (1 if bump_token else 0)
        try:
            _conn.execute(
                """UPDATE users
                   SET username=?, display_name=?, role=?, enabled=?, token_version=?, updated=?
                   WHERE id=?""",
                (new_username, new_display, new_role, 1 if new_enabled else 0, new_ver, time.time(), user_id),
            )
        except sqlite3.IntegrityError:
            raise ValueError("用户名已存在") from None
        updated = _conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    return _public_user(updated)


def change_user_password(
    user_id: int,
    new_password: str,
    *,
    current_password: str | None = None,
) -> dict[str, Any] | None:
    clean_pass = validate_password(new_password)
    with _lock, _conn:
        _ensure_initial_admin_locked()
        row = _conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if row is None:
            return None
        if current_password is not None and not verify_password(current_password, str(row["password_hash"])):
            raise ValueError("当前密码错误")
        new_ver = int(row["token_version"] or 1) + 1
        _conn.execute(
            "UPDATE users SET password_hash=?, token_version=?, updated=? WHERE id=?",
            (hash_password(clean_pass), new_ver, time.time(), user_id),
        )
        updated = _conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    return _public_user(updated)


def revoke_user_sessions(user_id: int) -> dict[str, Any] | None:
    with _lock, _conn:
        _ensure_initial_admin_locked()
        row = _conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if row is None:
            return None
        new_ver = int(row["token_version"] or 1) + 1
        _conn.execute(
            "UPDATE users SET token_version=?, updated=? WHERE id=?",
            (new_ver, time.time(), user_id),
        )
        updated = _conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    return _public_user(updated)


def touch_user_last_login_if_empty(user_id: int, login_ts: float) -> float:
    ts = max(1.0, min(float(login_ts), time.time()))
    with _lock, _conn:
        row = _conn.execute("SELECT last_login FROM users WHERE id=?", (user_id,)).fetchone()
        if row is None:
            return 0.0
        current = float(row["last_login"] or 0)
        if current > 0:
            return current
        _conn.execute("UPDATE users SET last_login=? WHERE id=?", (ts, user_id))
    return ts


def delete_user(user_id: int, *, actor_id: int | None = None) -> bool:
    with _lock, _conn:
        _ensure_initial_admin_locked()
        row = _conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if row is None:
            return False
        if actor_id is not None and int(row["id"]) == int(actor_id):
            raise ValueError("不能删除当前登录的账号")
        if str(row["role"]) == "admin" and bool(row["enabled"]):
            other_admins = _conn.execute(
                "SELECT COUNT(*) FROM users WHERE role='admin' AND enabled=1 AND id<>?",
                (user_id,),
            ).fetchone()[0]
            if other_admins == 0:
                raise ValueError("系统至少需要保留一名启用状态的管理员")
        _conn.execute("DELETE FROM users WHERE id=?", (user_id,))
    return True


ensure_initial_admin()
