"""store.py — تخزين حالة التطبيق في قاعدة بيانات، عشان مفيش داتا تضيع لما
السيرفر ينام أو يعمل restart.

- في الإنتاج: Neon Postgres (مجاني) عن طريق متغيّر البيئة DATABASE_URL.
- محلياً للتجربة: DATABASE_URL=sqlite:///state.db
- لو مفيش DATABASE_URL خالص: التطبيق بيشتغل في الذاكرة زي الأول (للمعاينة بس).
"""

import json
import os
import sqlite3
import time

DATABASE_URL = (
    os.environ.get("DATABASE_URL")
    or os.environ.get("POSTGRES_URL")
    or os.environ.get("POSTGRES_URL_NON_POOLING")
    or ""
).strip()
IS_POSTGRES = DATABASE_URL.startswith(("postgres://", "postgresql://"))
IS_SQLITE = DATABASE_URL.startswith("sqlite:///")


def enabled() -> bool:
    """هل في قاعدة بيانات متظبّطة؟"""
    return IS_POSTGRES or IS_SQLITE


def _connect():
    if IS_POSTGRES:
        import psycopg2  # بنستوردها هنا عشان التطبيق يشتغل محلياً من غيرها
        return psycopg2.connect(DATABASE_URL, sslmode="require")
    return sqlite3.connect(DATABASE_URL.replace("sqlite:///", "", 1), timeout=10)


def _sql(query: str) -> str:
    """Postgres بيستخدم %s و SQLite بيستخدم ? — بنحوّل حسب القاعدة."""
    return query if IS_POSTGRES else query.replace("%s", "?")


def _run(query: str, params=(), fetch=False):
    """تنفيذ استعلام واحد وبنقفل الاتصال. بسيط ومقروء، وكفاية لموقع صغير."""
    conn = _connect()
    try:
        cur = conn.cursor()
        cur.execute(_sql(query), params)
        rows = cur.fetchall() if fetch else None
        conn.commit()
        return rows
    finally:
        conn.close()


def _safe_create(sql: str):
    """بنعمل الجدول، ولو طلب تاني عمله في نفس اللحظة بنتجاهل التعارض."""
    try:
        _run(sql)
    except Exception:  # noqa: BLE001
        pass


def init():
    """بنعمل الجداول لو مش موجودة."""
    _safe_create("""CREATE TABLE IF NOT EXISTS app_state (
        id TEXT PRIMARY KEY,
        data TEXT NOT NULL,
        updated_at TEXT NOT NULL)""")
    _safe_create("""CREATE TABLE IF NOT EXISTS backup_meta (
        key TEXT PRIMARY KEY,
        value TEXT)""")
    if IS_POSTGRES:
        _safe_create("""CREATE TABLE IF NOT EXISTS snapshots (
            id BIGSERIAL PRIMARY KEY,
            taken_at TEXT NOT NULL,
            note TEXT,
            size INTEGER,
            data TEXT NOT NULL)""")
    else:
        _safe_create("""CREATE TABLE IF NOT EXISTS snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            taken_at TEXT NOT NULL,
            note TEXT,
            size INTEGER,
            data TEXT NOT NULL)""")
    # صور عناصر المتجر: كل صورة في سطر لوحدها عشان حالة اللعبة تفضل صغيرة
    _safe_create("""CREATE TABLE IF NOT EXISTS item_images (
        item_id INTEGER PRIMARY KEY,
        mime TEXT NOT NULL,
        data TEXT NOT NULL,
        updated_at TEXT NOT NULL)""")


def save_state(data: dict):
    """حفظ الحالة الحالية (سطر واحد بيتكتب فوق نفسه كل مرة)."""
    payload = json.dumps(data, ensure_ascii=False)
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    _run(
        """INSERT INTO app_state (id, data, updated_at) VALUES (%s, %s, %s)
           ON CONFLICT (id) DO UPDATE
           SET data = EXCLUDED.data, updated_at = EXCLUDED.updated_at""",
        ("main", payload, now),
    )


def load_state() -> dict | None:
    rows = _run("SELECT data FROM app_state WHERE id = %s", ("main",), fetch=True)
    if not rows:
        return None
    try:
        return json.loads(rows[0][0])
    except json.JSONDecodeError as exc:
        # الحالة موجودة بس مش مقروءة: ده مش "أول تشغيل"، ده عطل.
        # لازم نوقف بدل ما نشتغل على افتراضيات ونكتب فوق البيانات الحقيقية.
        raise RuntimeError(f"الحالة المحفوظة تالفة: {exc}") from exc


def save_snapshot(data: dict, note: str = "", keep: int = 24) -> int:
    """نسخة احتياطية كاملة، وبنمسح الأقدم بعد أول keep نسخة."""
    payload = json.dumps(data, ensure_ascii=False)
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    rows = _run(
        "INSERT INTO snapshots (taken_at, note, size, data) VALUES (%s, %s, %s, %s) RETURNING id",
        (now, note, len(payload), payload),
        fetch=True,
    )
    snapshot_id = int(rows[0][0]) if rows else 0
    _run(
        "DELETE FROM snapshots WHERE id NOT IN (SELECT id FROM snapshots ORDER BY id DESC LIMIT %s)",
        (keep,),
    )
    return snapshot_id


def list_snapshots(limit: int = 24) -> list[dict]:
    rows = _run(
        "SELECT id, taken_at, note, size FROM snapshots ORDER BY id DESC LIMIT %s",
        (limit,),
        fetch=True,
    )
    return [{"id": r[0], "taken_at": r[1], "note": r[2], "size": r[3]} for r in rows or []]


def get_snapshot(snapshot_id: int) -> dict | None:
    rows = _run("SELECT data FROM snapshots WHERE id = %s", (snapshot_id,), fetch=True)
    if not rows:
        return None
    try:
        return json.loads(rows[0][0])
    except json.JSONDecodeError:
        return None


def get_meta(key: str) -> str | None:
    rows = _run("SELECT value FROM backup_meta WHERE key = %s", (key,), fetch=True)
    return rows[0][0] if rows else None


def set_meta(key: str, value: str):
    _run(
        """INSERT INTO backup_meta (key, value) VALUES (%s, %s)
           ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value""",
        (key, value),
    )


# ---------------------------------------------------------------------------
# صور المتجر (سطر لكل صورة، مش جوه حالة اللعبة)
# ---------------------------------------------------------------------------
def save_item_image(item_id: int, mime: str, data_b64: str):
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    _run(
        """INSERT INTO item_images (item_id, mime, data, updated_at) VALUES (%s, %s, %s, %s)
           ON CONFLICT (item_id) DO UPDATE
           SET mime = EXCLUDED.mime, data = EXCLUDED.data, updated_at = EXCLUDED.updated_at""",
        (item_id, mime, data_b64, now),
    )


def get_item_image(item_id: int):
    rows = _run("SELECT mime, data FROM item_images WHERE item_id = %s", (item_id,), fetch=True)
    if not rows:
        return None
    return rows[0][0], rows[0][1]


def delete_item_image(item_id: int):
    _run("DELETE FROM item_images WHERE item_id = %s", (item_id,))
