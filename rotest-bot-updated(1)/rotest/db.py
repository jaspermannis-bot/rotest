"""SQLite persistence via aiosqlite."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import aiosqlite

SCHEMA = """
CREATE TABLE IF NOT EXISTS counters (
    name TEXT PRIMARY KEY,
    value INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY,
    username TEXT,
    timezone TEXT,
    active_tester_awarded INTEGER NOT NULL DEFAULT 0,
    active_tester_awarded_at TEXT,
    role_grant_pending INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tests (
    test_id TEXT PRIMARY KEY,
    test_type TEXT NOT NULL,
    status TEXT NOT NULL,
    host_id INTEGER NOT NULL,
    game_name TEXT NOT NULL,
    game_link TEXT NOT NULL,
    looking_for TEXT NOT NULL,
    requirements TEXT NOT NULL,
    platforms TEXT NOT NULL,
    tester_count INTEGER,
    per_tester_payment INTEGER NOT NULL DEFAULT 0,
    instant INTEGER NOT NULL DEFAULT 0,
    mod_list INTEGER NOT NULL DEFAULT 0,
    instant_fee INTEGER NOT NULL DEFAULT 0,
    mod_list_fee INTEGER NOT NULL DEFAULT 0,
    tester_subtotal INTEGER NOT NULL DEFAULT 0,
    total_payment INTEGER NOT NULL DEFAULT 0,
    start_unix INTEGER,
    end_unix INTEGER,
    duration_minutes INTEGER,
    timezone TEXT,
    type_fee INTEGER NOT NULL DEFAULT 0,
    ticket_channel_id INTEGER,
    announcement_channel_id INTEGER,
    announcement_message_id INTEGER,
    listing_channel_id INTEGER,
    listing_message_id INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS participants (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    test_id TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    joined_at TEXT NOT NULL,
    UNIQUE(test_id, user_id),
    FOREIGN KEY(test_id) REFERENCES tests(test_id)
);

CREATE TABLE IF NOT EXISTS completions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    test_id TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    completed_at TEXT NOT NULL,
    UNIQUE(test_id, user_id),
    FOREIGN KEY(test_id) REFERENCES tests(test_id)
);

CREATE TABLE IF NOT EXISTS rewards (
    reward_id TEXT PRIMARY KEY,
    test_id TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    amount INTEGER NOT NULL,
    pending INTEGER NOT NULL,
    paid INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    UNIQUE(test_id, user_id)
);

CREATE TABLE IF NOT EXISTS payments (
    payment_id TEXT PRIMARY KEY,
    reward_id TEXT NOT NULL,
    test_id TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    amount INTEGER NOT NULL,
    staff_id INTEGER NOT NULL,
    paid_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS edits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    test_id TEXT NOT NULL,
    editor_id INTEGER NOT NULL,
    field TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT,
    edited_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS wallet (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    amount INTEGER NOT NULL,
    test_id TEXT,
    staff_id INTEGER,
    note TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS blacklist (
    user_id INTEGER PRIMARY KEY,
    expires_unix INTEGER NOT NULL,
    given_by INTEGER NOT NULL,
    reason TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS bugs (
    test_id TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    counted INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(test_id, user_id)
);

CREATE TABLE IF NOT EXISTS scheduled_dms (
    dm_key TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    template TEXT NOT NULL,
    due_unix INTEGER NOT NULL,
    payload TEXT,
    sent INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS achievements (
    user_id INTEGER NOT NULL,
    key TEXT NOT NULL,
    awarded_at TEXT NOT NULL,
    PRIMARY KEY(user_id, key)
);

CREATE TABLE IF NOT EXISTS tickets (
    ticket_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    test_id TEXT,
    channel_id INTEGER,
    message_id INTEGER,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
DROP INDEX IF EXISTS tickets_one_open;
CREATE UNIQUE INDEX IF NOT EXISTS tickets_one_open_nonreport
    ON tickets(user_id, kind) WHERE status = 'open' AND kind != 'report';
CREATE UNIQUE INDEX IF NOT EXISTS tickets_one_report
    ON tickets(test_id, user_id) WHERE kind = 'report';

CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    action TEXT NOT NULL,
    actor_id INTEGER NOT NULL,
    target_type TEXT,
    target_id TEXT,
    details TEXT,
    created_at TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _row_to_dict(row: aiosqlite.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    data = dict(row)
    if data.get("test_type") == "private":  # legacy rows
        data["test_type"] = "vip"
    if "platforms" in data and isinstance(data["platforms"], str):
        try:
            data["platforms"] = json.loads(data["platforms"])
        except json.JSONDecodeError:
            data["platforms"] = [data["platforms"]]
    return data


class Database:
    def __init__(self, path: str | Path):
        self.path = str(path)
        self._db: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._db = await aiosqlite.connect(self.path)
        self._db.row_factory = aiosqlite.Row
        await self._db.execute("PRAGMA foreign_keys = ON")
        await self._db.execute("PRAGMA journal_mode = WAL")
        await self._db.executescript(SCHEMA)
        await self._migrate()
        await self._db.commit()

    async def _migrate(self) -> None:
        async with self._db.execute("PRAGMA table_info(tests)") as cur:
            cols = {row[1] for row in await cur.fetchall()}
        for col, ddl in (
            ("type_fee", "INTEGER NOT NULL DEFAULT 0"),
            ("charged", "INTEGER NOT NULL DEFAULT 0"),
            ("lock_unix", "INTEGER"),
            ("locked", "INTEGER NOT NULL DEFAULT 0"),
        ):
            if col not in cols:
                await self._db.execute(f"ALTER TABLE tests ADD COLUMN {col} {ddl}")
        await self._db.execute("UPDATE tests SET test_type = 'vip' WHERE test_type = 'private'")
        async with self._db.execute("PRAGMA table_info(rewards)") as cur:
            rcols = {row[1] for row in await cur.fetchall()}
        for col in ("gross", "fee"):
            if col not in rcols:
                await self._db.execute(f"ALTER TABLE rewards ADD COLUMN {col} INTEGER NOT NULL DEFAULT 0")

    async def get_kv(self, key: str) -> str | None:
        async with self.db.execute("SELECT value FROM kv WHERE key = ?", (key,)) as cur:
            row = await cur.fetchone()
        return None if row is None else str(row[0])

    async def set_kv(self, key: str, value: str) -> None:
        await self.db.execute(
            "INSERT INTO kv(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        await self.db.commit()

    @property
    def db(self) -> aiosqlite.Connection:
        if self._db is None:
            raise RuntimeError("Database is not connected")
        return self._db

    async def close(self) -> None:
        if self._db is not None:
            await self._db.close()
            self._db = None

    async def next_id(self, name: str, prefix: str, width: int = 4) -> str:
        async with self.db.execute(
            "INSERT INTO counters(name, value) VALUES(?, 1) "
            "ON CONFLICT(name) DO UPDATE SET value = value + 1 "
            "RETURNING value",
            (name,),
        ) as cur:
            row = await cur.fetchone()
        await self.db.commit()
        return f"{prefix}-{int(row[0]):0{width}d}"

    async def upsert_user(self, user_id: int, username: str | None = None) -> dict[str, Any]:
        now = _now()
        await self.db.execute(
            "INSERT INTO users(user_id, username, created_at, updated_at) "
            "VALUES(?, ?, ?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET "
            "username = COALESCE(excluded.username, users.username), "
            "updated_at = excluded.updated_at",
            (user_id, username, now, now),
        )
        await self.db.commit()
        return await self.get_user(user_id)  # type: ignore[return-value]

    async def get_user(self, user_id: int) -> dict[str, Any] | None:
        async with self.db.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)) as cur:
            return _row_to_dict(await cur.fetchone())

    async def set_timezone(self, user_id: int, timezone_name: str, username: str | None = None) -> None:
        await self.upsert_user(user_id, username)
        await self.db.execute(
            "UPDATE users SET timezone = ?, updated_at = ? WHERE user_id = ?",
            (timezone_name, _now(), user_id),
        )
        await self.db.commit()

    async def set_role_award(
        self,
        user_id: int,
        *,
        awarded: bool,
        pending_grant: bool = False,
    ) -> None:
        await self.db.execute(
            "UPDATE users SET active_tester_awarded = ?, active_tester_awarded_at = ?, "
            "role_grant_pending = ?, updated_at = ? WHERE user_id = ?",
            (1 if awarded else 0, _now() if awarded else None, 1 if pending_grant else 0, _now(), user_id),
        )
        await self.db.commit()

    async def users_with_pending_role_grant(self) -> list[dict[str, Any]]:
        async with self.db.execute(
            "SELECT * FROM users WHERE role_grant_pending = 1"
        ) as cur:
            rows = await cur.fetchall()
        return [_row_to_dict(r) for r in rows]  # type: ignore[misc]

    async def create_test(self, data: dict[str, Any]) -> dict[str, Any]:
        cols = [
            "test_id", "test_type", "status", "host_id", "game_name", "game_link",
            "looking_for", "requirements", "platforms", "tester_count",
            "per_tester_payment", "instant", "mod_list", "instant_fee", "mod_list_fee",
            "tester_subtotal", "total_payment", "type_fee", "start_unix", "end_unix",
            "duration_minutes", "timezone", "ticket_channel_id", "created_at", "updated_at",
        ]
        payload = dict(data)
        if payload.get("test_type") == "private":
            payload["test_type"] = "vip"
        payload["platforms"] = json.dumps(payload.get("platforms") or [])
        payload["instant"] = 1 if payload.get("instant") else 0
        payload["mod_list"] = 1 if payload.get("mod_list") else 0
        now = _now()
        payload.setdefault("created_at", now)
        payload["updated_at"] = now
        values = [payload.get(c) for c in cols]
        placeholders = ", ".join("?" for _ in cols)
        await self.db.execute(
            f"INSERT INTO tests ({', '.join(cols)}) VALUES ({placeholders})",
            values,
        )
        await self.db.commit()
        return await self.get_test(payload["test_id"])  # type: ignore[return-value]

    async def get_test(self, test_id: str) -> dict[str, Any] | None:
        async with self.db.execute("SELECT * FROM tests WHERE test_id = ?", (test_id,)) as cur:
            return _row_to_dict(await cur.fetchone())

    async def update_test(self, test_id: str, **fields: Any) -> dict[str, Any] | None:
        if not fields:
            return await self.get_test(test_id)
        fields = dict(fields)
        if "platforms" in fields and not isinstance(fields["platforms"], str):
            fields["platforms"] = json.dumps(fields["platforms"])
        for flag in ("instant", "mod_list"):
            if flag in fields and not isinstance(fields[flag], int):
                fields[flag] = 1 if fields[flag] else 0
        fields["updated_at"] = _now()
        assignments = ", ".join(f"{k} = ?" for k in fields)
        await self.db.execute(
            f"UPDATE tests SET {assignments} WHERE test_id = ?",
            [*fields.values(), test_id],
        )
        await self.db.commit()
        return await self.get_test(test_id)

    async def list_tests(self, *, statuses: list[str] | None = None) -> list[dict[str, Any]]:
        if statuses:
            placeholders = ", ".join("?" for _ in statuses)
            sql = f"SELECT * FROM tests WHERE status IN ({placeholders}) ORDER BY start_unix ASC"
            params: tuple[Any, ...] = tuple(statuses)
        else:
            sql = "SELECT * FROM tests ORDER BY created_at DESC"
            params = ()
        async with self.db.execute(sql, params) as cur:
            rows = await cur.fetchall()
        return [_row_to_dict(r) for r in rows]  # type: ignore[misc]

    async def add_participant(self, test_id: str, user_id: int) -> None:
        await self.db.execute(
            "INSERT INTO participants(test_id, user_id, joined_at) VALUES(?, ?, ?)",
            (test_id, user_id, _now()),
        )
        await self.db.commit()

    async def remove_participant(self, test_id: str, user_id: int) -> bool:
        cur = await self.db.execute(
            "DELETE FROM participants WHERE test_id = ? AND user_id = ?",
            (test_id, user_id),
        )
        await self.db.commit()
        return cur.rowcount > 0

    async def list_participants(self, test_id: str) -> list[dict[str, Any]]:
        async with self.db.execute(
            "SELECT * FROM participants WHERE test_id = ? ORDER BY joined_at ASC",
            (test_id,),
        ) as cur:
            rows = await cur.fetchall()
        return [dict(r) for r in rows]

    async def participant_count(self, test_id: str) -> int:
        async with self.db.execute(
            "SELECT COUNT(*) AS n FROM participants WHERE test_id = ?", (test_id,)
        ) as cur:
            row = await cur.fetchone()
        return int(row[0]) if row else 0

    async def is_participant(self, test_id: str, user_id: int) -> bool:
        async with self.db.execute(
            "SELECT 1 FROM participants WHERE test_id = ? AND user_id = ?",
            (test_id, user_id),
        ) as cur:
            return await cur.fetchone() is not None

    async def add_completion(self, test_id: str, user_id: int) -> None:
        await self.db.execute(
            "INSERT INTO completions(test_id, user_id, completed_at) VALUES(?, ?, ?)",
            (test_id, user_id, _now()),
        )
        await self.db.commit()

    async def has_completion(self, test_id: str, user_id: int) -> bool:
        async with self.db.execute(
            "SELECT 1 FROM completions WHERE test_id = ? AND user_id = ?",
            (test_id, user_id),
        ) as cur:
            return await cur.fetchone() is not None

    async def completion_counts(self, user_id: int) -> dict[str, int]:
        async with self.db.execute(
            "SELECT t.test_type, COUNT(*) AS n FROM completions c "
            "JOIN tests t ON t.test_id = c.test_id "
            "WHERE c.user_id = ? GROUP BY t.test_type",
            (user_id,),
        ) as cur:
            rows = await cur.fetchall()
        counts = {"volunteer": 0, "paid": 0, "vip": 0}
        for row in rows:
            counts[row[0]] = int(row[1])
        counts["total"] = sum(counts.values())
        return counts

    async def completion_history(self, user_id: int, limit: int = 15) -> list[dict[str, Any]]:
        async with self.db.execute(
            "SELECT c.completed_at, t.test_id, t.test_type, t.game_name "
            "FROM completions c JOIN tests t ON t.test_id = c.test_id "
            "WHERE c.user_id = ? ORDER BY c.completed_at DESC LIMIT ?",
            (user_id, limit),
        ) as cur:
            rows = await cur.fetchall()
        return [dict(r) for r in rows]

    async def create_reward_row(
        self, reward_id: str, test_id: str, user_id: int, amount: int,
        gross: int | None = None, fee: int = 0,
    ) -> dict[str, Any]:
        await self.db.execute(
            "INSERT INTO rewards(reward_id, test_id, user_id, amount, pending, paid, created_at, gross, fee) "
            "VALUES(?, ?, ?, ?, ?, 0, ?, ?, ?)",
            (reward_id, test_id, user_id, amount, amount, _now(), amount if gross is None else gross, fee),
        )
        await self.db.commit()
        return await self.get_reward(test_id, user_id)  # type: ignore[return-value]

    async def get_reward(self, test_id: str, user_id: int) -> dict[str, Any] | None:
        async with self.db.execute(
            "SELECT * FROM rewards WHERE test_id = ? AND user_id = ?",
            (test_id, user_id),
        ) as cur:
            return _row_to_dict(await cur.fetchone())

    async def get_reward_by_id(self, reward_id: str) -> dict[str, Any] | None:
        async with self.db.execute(
            "SELECT * FROM rewards WHERE reward_id = ?", (reward_id,)
        ) as cur:
            return _row_to_dict(await cur.fetchone())

    async def list_rewards(self, user_id: int) -> list[dict[str, Any]]:
        async with self.db.execute(
            "SELECT * FROM rewards WHERE user_id = ? ORDER BY created_at DESC",
            (user_id,),
        ) as cur:
            rows = await cur.fetchall()
        return [dict(r) for r in rows]

    async def list_pending_rewards(
        self,
        *,
        since_iso: str,
        until_iso: str,
        user_ids: list[int] | None = None,
    ) -> list[dict[str, Any]]:
        sql = (
            "SELECT r.*, u.username FROM rewards r "
            "LEFT JOIN users u ON u.user_id = r.user_id "
            "WHERE r.pending > 0 AND r.created_at >= ? AND r.created_at < ?"
        )
        params: list[object] = [since_iso, until_iso]
        if user_ids:
            placeholders = ", ".join("?" for _ in user_ids)
            sql += f" AND r.user_id IN ({placeholders})"
            params.extend(user_ids)
        sql += " ORDER BY r.created_at ASC"
        async with self.db.execute(sql, params) as cur:
            rows = await cur.fetchall()
        return [dict(r) for r in rows]

    async def update_reward_balances(self, reward_id: str, pending: int, paid: int) -> None:
        await self.db.execute(
            "UPDATE rewards SET pending = ?, paid = ? WHERE reward_id = ?",
            (pending, paid, reward_id),
        )
        await self.db.commit()

    async def add_payment(
        self,
        payment_id: str,
        reward_id: str,
        test_id: str,
        user_id: int,
        amount: int,
        staff_id: int,
    ) -> None:
        await self.db.execute(
            "INSERT INTO payments(payment_id, reward_id, test_id, user_id, amount, staff_id, paid_at) "
            "VALUES(?, ?, ?, ?, ?, ?, ?)",
            (payment_id, reward_id, test_id, user_id, amount, staff_id, _now()),
        )
        await self.db.commit()

    async def record_edit(
        self, test_id: str, editor_id: int, field: str, old: Any, new: Any
    ) -> None:
        await self.db.execute(
            "INSERT INTO edits(test_id, editor_id, field, old_value, new_value, edited_at) "
            "VALUES(?, ?, ?, ?, ?, ?)",
            (test_id, editor_id, field, None if old is None else str(old), str(new), _now()),
        )
        await self.db.commit()

    async def list_edits(self, test_id: str) -> list[dict[str, Any]]:
        async with self.db.execute(
            "SELECT * FROM edits WHERE test_id = ? ORDER BY edited_at ASC", (test_id,)
        ) as cur:
            rows = await cur.fetchall()
        return [dict(r) for r in rows]

    async def add_audit(
        self,
        action: str,
        actor_id: int,
        target_type: str | None = None,
        target_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        await self.db.execute(
            "INSERT INTO audit_logs(action, actor_id, target_type, target_id, details, created_at) "
            "VALUES(?, ?, ?, ?, ?, ?)",
            (
                action,
                actor_id,
                target_type,
                target_id,
                json.dumps(details) if details is not None else None,
                _now(),
            ),
        )
        await self.db.commit()

    # ---------- dev wallet ----------

    async def add_wallet(
        self, user_id: int, kind: str, amount: int, *, test_id: str | None = None,
        staff_id: int | None = None, note: str | None = None,
    ) -> None:
        await self.db.execute(
            "INSERT INTO wallet(user_id, kind, amount, test_id, staff_id, note, created_at) "
            "VALUES(?, ?, ?, ?, ?, ?, ?)",
            (user_id, kind, int(amount), test_id, staff_id, note, _now()),
        )
        await self.db.commit()

    async def wallet_rows(self, user_id: int) -> list[dict[str, Any]]:
        async with self.db.execute(
            "SELECT * FROM wallet WHERE user_id = ? ORDER BY id ASC", (user_id,)
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]

    # ---------- blacklist ----------

    async def set_blacklist(self, user_id: int, expires_unix: int, given_by: int, reason: str | None = None) -> None:
        await self.db.execute(
            "INSERT INTO blacklist(user_id, expires_unix, given_by, reason, created_at) VALUES(?, ?, ?, ?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET expires_unix = excluded.expires_unix, "
            "given_by = excluded.given_by, reason = excluded.reason",
            (user_id, int(expires_unix), given_by, reason, _now()),
        )
        await self.db.commit()

    async def get_blacklist(self, user_id: int) -> dict[str, Any] | None:
        async with self.db.execute("SELECT * FROM blacklist WHERE user_id = ?", (user_id,)) as cur:
            return _row_to_dict(await cur.fetchone())

    async def remove_blacklist(self, user_id: int) -> bool:
        cur = await self.db.execute("DELETE FROM blacklist WHERE user_id = ?", (user_id,))
        await self.db.commit()
        return cur.rowcount > 0

    async def due_blacklists(self, now: int) -> list[dict[str, Any]]:
        async with self.db.execute(
            "SELECT * FROM blacklist WHERE expires_unix <= ? ORDER BY expires_unix", (int(now),)
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]

    # ---------- volunteer bugs / locks ----------

    async def get_bugs(self, test_id: str, user_id: int) -> int:
        async with self.db.execute(
            "SELECT counted FROM bugs WHERE test_id = ? AND user_id = ?", (test_id, user_id)
        ) as cur:
            row = await cur.fetchone()
        return 0 if row is None else int(row[0])

    async def set_bugs(self, test_id: str, user_id: int, counted: int) -> None:
        await self.db.execute(
            "INSERT INTO bugs(test_id, user_id, counted) VALUES(?, ?, ?) "
            "ON CONFLICT(test_id, user_id) DO UPDATE SET counted = excluded.counted",
            (test_id, user_id, int(counted)),
        )
        await self.db.commit()

    async def due_locks(self, now: int) -> list[dict[str, Any]]:
        async with self.db.execute(
            "SELECT * FROM tests WHERE test_type = 'volunteer' AND locked = 0 AND lock_unix IS NOT NULL "
            "AND lock_unix <= ? AND status IN ('upcoming', 'active', 'ended')",
            (int(now),),
        ) as cur:
            return [_row_to_dict(r) for r in await cur.fetchall()]  # type: ignore[misc]

    # ---------- leaderboard ----------

    async def _scores(self, sql: str) -> dict[int, int]:
        async with self.db.execute(sql) as cur:
            return {int(r[0]): int(r[1] or 0) for r in await cur.fetchall()}

    async def leaderboard_scores(self, kind: str) -> dict[int, int]:
        if kind == "earned":
            return await self._scores("SELECT user_id, SUM(amount) FROM rewards GROUP BY user_id")
        if kind == "tested":
            return await self._scores(
                "SELECT user_id, COUNT(DISTINCT test_id) FROM completions GROUP BY user_id"
            )
        if kind == "paid_out":
            return await self._scores(
                "SELECT t.host_id, SUM(CASE WHEN r.gross > 0 THEN r.gross ELSE r.amount END) "
                "FROM rewards r JOIN tests t ON t.test_id = r.test_id GROUP BY t.host_id"
            )
        raise ValueError(f"Unknown leaderboard: {kind}")

    async def completion_times(self) -> dict[int, list[str]]:
        out: dict[int, list[str]] = {}
        async with self.db.execute("SELECT user_id, completed_at FROM completions") as cur:
            for r in await cur.fetchall():
                out.setdefault(int(r[0]), []).append(str(r[1]))
        return out

    # ---------- scheduled DMs (dm_key is unique, so nothing is sent twice) ----------

    async def schedule_dm(self, dm_key: str, user_id: int, template: str, due_unix: int,
                          payload: dict[str, Any] | None = None) -> bool:
        cur = await self.db.execute(
            "INSERT OR IGNORE INTO scheduled_dms(dm_key, user_id, template, due_unix, payload) VALUES(?, ?, ?, ?, ?)",
            (dm_key, user_id, template, int(due_unix), json.dumps(payload or {})),
        )
        await self.db.commit()
        return cur.rowcount > 0

    async def due_dms(self, now: int) -> list[dict[str, Any]]:
        async with self.db.execute(
            "SELECT * FROM scheduled_dms WHERE sent = 0 AND due_unix <= ? ORDER BY due_unix", (int(now),)
        ) as cur:
            rows = [dict(r) for r in await cur.fetchall()]
        for r in rows:
            r["payload"] = json.loads(r.get("payload") or "{}")
        return rows

    async def mark_dm_sent(self, dm_key: str, status: int = 1) -> None:
        await self.db.execute("UPDATE scheduled_dms SET sent = ? WHERE dm_key = ?", (status, dm_key))
        await self.db.commit()

    async def resume_rows(self, user_id: int) -> list[dict[str, Any]]:
        async with self.db.execute(
            "SELECT t.test_id, t.game_name, t.host_id, t.test_type, c.completed_at, "
            "COALESCE(r.amount, 0) AS earned, COALESCE(r.fee, 0) AS fee "
            "FROM completions c JOIN tests t ON t.test_id = c.test_id "
            "LEFT JOIN rewards r ON r.test_id = c.test_id AND r.user_id = c.user_id "
            "WHERE c.user_id = ? ORDER BY c.completed_at ASC",
            (user_id,),
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]

    # ---------- achievements / stats ----------

    async def add_achievement(self, user_id: int, key: str) -> bool:
        cur = await self.db.execute(
            "INSERT OR IGNORE INTO achievements(user_id, key, awarded_at) VALUES(?, ?, ?)", (user_id, key, _now()))
        await self.db.commit()
        return cur.rowcount > 0

    async def list_achievements(self, user_id: int) -> list[str]:
        async with self.db.execute(
            "SELECT key FROM achievements WHERE user_id = ? ORDER BY awarded_at, key", (user_id,)) as cur:
            return [str(r[0]) for r in await cur.fetchall()]

    async def scalar(self, sql: str, params: tuple = ()) -> int:
        async with self.db.execute(sql, params) as cur:
            row = await cur.fetchone()
        return int((row[0] if row else 0) or 0)

    async def tester_platforms(self, user_id: int) -> list[str]:
        async with self.db.execute(
            "SELECT t.platforms FROM completions c JOIN tests t ON t.test_id = c.test_id WHERE c.user_id = ?",
            (user_id,)) as cur:
            rows = await cur.fetchall()
        seen: list[str] = []
        for r in rows:
            try:
                plats = json.loads(r[0] or "[]")
            except json.JSONDecodeError:
                plats = [r[0]]
            for p in plats:
                if p not in seen:
                    seen.append(p)
        return seen

    async def week_stats(self, since_iso: str, until_iso: str) -> list[tuple[int, int, int]]:
        """(user_id, tests completed, net Robux) within [since, until), best first."""
        async with self.db.execute(
            "SELECT c.user_id, COUNT(*), COALESCE(SUM(r.amount), 0) FROM completions c "
            "LEFT JOIN rewards r ON r.test_id = c.test_id AND r.user_id = c.user_id "
            "WHERE c.completed_at >= ? AND c.completed_at < ? GROUP BY c.user_id "
            "ORDER BY COALESCE(SUM(r.amount), 0) DESC, COUNT(*) DESC, c.user_id",
            (since_iso, until_iso)) as cur:
            return [(int(a), int(b), int(c)) for a, b, c in await cur.fetchall()]

    async def dev_tests(self, host_id: int) -> list[dict[str, Any]]:
        async with self.db.execute(
            "SELECT t.test_id, t.game_name, t.test_type, t.status, t.tester_count, t.created_at, "
            "(SELECT COUNT(*) FROM participants p WHERE p.test_id = t.test_id) AS testers, "
            "(SELECT COALESCE(SUM(counted), 0) FROM bugs b WHERE b.test_id = t.test_id) AS bugs, "
            "(SELECT COALESCE(SUM(CASE kind WHEN 'charge' THEN amount WHEN 'refund' THEN -amount ELSE 0 END), 0) "
            " FROM wallet w WHERE w.test_id = t.test_id AND w.user_id = t.host_id) AS spend "
            "FROM tests t WHERE t.host_id = ? ORDER BY t.created_at DESC", (host_id,)) as cur:
            rows = [dict(r) for r in await cur.fetchall()]
        for r in rows:
            if r.get("test_type") == "private":
                r["test_type"] = "vip"
        return rows

    # ---------- tickets ----------

    async def create_ticket(
        self, ticket_id: str, kind: str, user_id: int, *, test_id: str | None = None,
        channel_id: int | None = None, message_id: int | None = None, status: str = "open",
    ) -> dict[str, Any]:
        now = _now()
        await self.db.execute(
            "INSERT INTO tickets(ticket_id, kind, user_id, test_id, channel_id, message_id, status, created_at, updated_at) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (ticket_id, kind, user_id, test_id, channel_id, message_id, status, now, now),
        )
        await self.db.commit()
        return await self.get_ticket(ticket_id)  # type: ignore[return-value]

    async def get_ticket(self, ticket_id: str) -> dict[str, Any] | None:
        async with self.db.execute("SELECT * FROM tickets WHERE ticket_id = ?", (ticket_id,)) as cur:
            return _row_to_dict(await cur.fetchone())

    async def get_ticket_by_channel(self, channel_id: int) -> dict[str, Any] | None:
        async with self.db.execute("SELECT * FROM tickets WHERE channel_id = ?", (channel_id,)) as cur:
            return _row_to_dict(await cur.fetchone())

    async def open_ticket_for(self, user_id: int, kind: str) -> dict[str, Any] | None:
        async with self.db.execute(
            "SELECT * FROM tickets WHERE user_id = ? AND kind = ? AND status = 'open'", (user_id, kind)
        ) as cur:
            return _row_to_dict(await cur.fetchone())

    async def reports_for_test(self, test_id: str) -> list[dict[str, Any]]:
        async with self.db.execute(
            "SELECT * FROM tickets WHERE kind = 'report' AND test_id = ? AND channel_id IS NOT NULL",
            (test_id,),
        ) as cur:
            return [dict(row) for row in await cur.fetchall()]

    async def list_open_tickets(self) -> list[dict[str, Any]]:
        async with self.db.execute("SELECT * FROM tickets WHERE status = 'open' ORDER BY created_at") as cur:
            return [dict(r) for r in await cur.fetchall()]

    async def update_ticket(self, ticket_id: str, **fields: Any) -> dict[str, Any] | None:
        if not fields:
            return await self.get_ticket(ticket_id)
        fields = dict(fields)
        fields["updated_at"] = _now()
        assignments = ", ".join(f"{k} = ?" for k in fields)
        await self.db.execute(f"UPDATE tickets SET {assignments} WHERE ticket_id = ?", [*fields.values(), ticket_id])
        await self.db.commit()
        return await self.get_ticket(ticket_id)
