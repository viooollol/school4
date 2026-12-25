import aiosqlite
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Any, Optional

from config import (
    DB_PATH,
    CHIEF_ADMIN_IDS,
    DEFAULT_JUNIOR_ADMIN_IDS,
    MAINTENANCE_MODE_KEY,
)

logger = logging.getLogger(__name__)


class Database:
    def __init__(self, db_path: str = DB_PATH):
        self.db_path = db_path

    def _ensure_dir(self) -> None:
        directory = os.path.dirname(self.db_path)
        if directory and not os.path.exists(directory):
            os.makedirs(directory, exist_ok=True)

    @asynccontextmanager
    async def _connect(self):
        self._ensure_dir()
        async with aiosqlite.connect(self.db_path) as conn:
            conn.row_factory = aiosqlite.Row
            yield conn

    async def init(self) -> None:
        async with self._connect() as conn:
            await conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS admins (
                    id            INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id       INTEGER UNIQUE NOT NULL,
                    username      TEXT,
                    role          TEXT NOT NULL DEFAULT 'junior',
                    added_by      INTEGER,
                    added_at      TEXT NOT NULL,
                    is_active     INTEGER DEFAULT 1
                );

                CREATE TABLE IF NOT EXISTS blocked_users (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id         INTEGER UNIQUE NOT NULL,
                    blocked_by      INTEGER,
                    blocked_at      TEXT NOT NULL,
                    reason          TEXT,
                    block_type      TEXT DEFAULT 'temporary',
                    auto_unblock_at TEXT,
                    previously_blocked INTEGER DEFAULT 0,
                    is_active       INTEGER DEFAULT 1
                );

                CREATE TABLE IF NOT EXISTS anonymous_messages (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id         INTEGER NOT NULL,
                    message_type    TEXT NOT NULL DEFAULT 'text',
                    file_id         TEXT,
                    text            TEXT,
                    created_at      TEXT NOT NULL,
                    is_blocked      INTEGER DEFAULT 0,
                    is_forwarded    INTEGER DEFAULT 0,
                    is_deleted      INTEGER DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS schedule_posts (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    file_id         TEXT NOT NULL,
                    caption         TEXT,
                    posted_by       INTEGER NOT NULL,
                    posted_at       TEXT NOT NULL,
                    next_allowed_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS settings (
                    key   TEXT PRIMARY KEY,
                    value TEXT
                );

                CREATE TABLE IF NOT EXISTS user_rules_accepted (
                    user_id     INTEGER PRIMARY KEY,
                    accepted_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS school_events (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    title           TEXT NOT NULL,
                    description     TEXT,
                    event_date      TEXT NOT NULL,
                    photo_id        TEXT,
                    created_by      INTEGER,
                    created_at      TEXT NOT NULL,
                    is_active       INTEGER DEFAULT 1
                );

                CREATE TABLE IF NOT EXISTS users (
                    user_id     INTEGER PRIMARY KEY,
                    username    TEXT,
                    first_seen  TEXT NOT NULL,
                    last_seen   TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS broadcasts (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    text            TEXT NOT NULL,
                    prefix          TEXT,
                    sent_at         TEXT NOT NULL,
                    sent_by         INTEGER NOT NULL,
                    sent_to_channel INTEGER DEFAULT 0,
                    channel_message_id INTEGER
                );

                CREATE TABLE IF NOT EXISTS user_warnings (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id         INTEGER NOT NULL,
                    warning_count   INTEGER DEFAULT 1,
                    last_warning_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS user_message_stats (
                    user_id     INTEGER PRIMARY KEY,
                    count       INTEGER DEFAULT 0,
                    window_start TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS president_proposals (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id         INTEGER NOT NULL,
                    text            TEXT NOT NULL,
                    status          TEXT NOT NULL DEFAULT 'pending',
                    admin_response  TEXT,
                    filtered_word   TEXT,
                    decided_by      INTEGER,
                    created_at      TEXT NOT NULL,
                    updated_at      TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_admins_user_id ON admins(user_id);
                CREATE INDEX IF NOT EXISTS idx_blocked_user_id ON blocked_users(user_id);
                CREATE INDEX IF NOT EXISTS idx_messages_user_id ON anonymous_messages(user_id);
                CREATE INDEX IF NOT EXISTS idx_warnings_user_id ON user_warnings(user_id);
                CREATE INDEX IF NOT EXISTS idx_msg_stats_user_id ON user_message_stats(user_id);
                CREATE INDEX IF NOT EXISTS idx_proposals_user_id ON president_proposals(user_id);
                """
            )

            now = datetime.utcnow().isoformat()

            for chief_id in CHIEF_ADMIN_IDS:
                await conn.execute(
                    "INSERT OR IGNORE INTO admins (user_id, username, role, added_by, added_at, is_active) "
                    "VALUES (?, NULL, 'chief', NULL, ?, 1)",
                    (chief_id, now),
                )

            for junior_id in DEFAULT_JUNIOR_ADMIN_IDS:
                if junior_id not in CHIEF_ADMIN_IDS:
                    await conn.execute(
                        "INSERT OR IGNORE INTO admins (user_id, username, role, added_by, added_at, is_active) "
                        "VALUES (?, NULL, 'junior', NULL, ?, 1)",
                        (junior_id, now),
                    )

            defaults = {
                "schedule_channel_id": "0",
                "schedule_cooldown_hours": "3",
                "maintenance_mode": "0",
            }
            for key, value in defaults.items():
                await conn.execute(
                    "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                    (key, value),
                )

            await conn.commit()
        logger.info("База данных инициализирована: %s", self.db_path)

        # Миграция: добавляем колонку is_deleted, если её нет в существующей БД
        try:
            async with self._connect() as conn:
                await conn.execute("ALTER TABLE anonymous_messages ADD COLUMN is_deleted INTEGER DEFAULT 0")
                await conn.commit()
        except Exception:
            # Колонка уже существует — игнорируем
            pass

        # Миграция: добавляем колонку is_forwarded, если её нет в существующей БД
        try:
            async with self._connect() as conn:
                await conn.execute("ALTER TABLE anonymous_messages ADD COLUMN is_forwarded INTEGER DEFAULT 0")
                await conn.commit()
        except Exception:
            # Колонка уже существует — игнорируем
            pass

        # Миграция: добавляем колонку filtered_word (слово, вызвавшее срабатывание фильтра мата)
        try:
            async with self._connect() as conn:
                await conn.execute("ALTER TABLE anonymous_messages ADD COLUMN filtered_word TEXT")
                await conn.commit()
        except Exception:
            # Колонка уже существует — игнорируем
            pass

        # Миграция: добавляем колонку photo_id в таблицу school_events
        try:
            async with self._connect() as conn:
                await conn.execute("ALTER TABLE school_events ADD COLUMN photo_id TEXT")
                await conn.commit()
        except Exception:
            # Колонка уже существует — игнорируем
            pass

        # Миграция: добавляем новые колонки в blocked_users
        for column_sql in [
            "ALTER TABLE blocked_users ADD COLUMN block_type TEXT DEFAULT 'temporary'",
            "ALTER TABLE blocked_users ADD COLUMN auto_unblock_at TEXT",
            "ALTER TABLE blocked_users ADD COLUMN previously_blocked INTEGER DEFAULT 0",
            "ALTER TABLE blocked_users ADD COLUMN is_active INTEGER DEFAULT 1",
        ]:
            try:
                async with self._connect() as conn:
                    await conn.execute(column_sql)
                    await conn.commit()
            except Exception:
                # Колонка уже существует — игнорируем
                pass

    # ---------------- admins ----------------

    async def add_admin(
        self, user_id: int, username: str | None, added_by: int, role: str = "junior"
    ) -> bool:
        now = datetime.utcnow().isoformat()
        try:
            async with self._connect() as conn:
                await conn.execute(
                    "INSERT OR IGNORE INTO admins (user_id, username, role, added_by, added_at, is_active) "
                    "VALUES (?, ?, ?, ?, ?, 1)",
                    (user_id, username, role, added_by, now),
                )
                await conn.commit()
                return True
        except Exception:
            logger.exception("Ошибка добавления админа")
            return False

    async def remove_admin(self, user_id: int) -> bool:
        async with self._connect() as conn:
            cursor = await conn.execute(
                "UPDATE admins SET is_active = 0 WHERE user_id = ? AND role != 'chief'",
                (user_id,),
            )
            await conn.commit()
            return cursor.rowcount > 0

    async def get_admins(self, active_only: bool = True) -> list[dict[str, Any]]:
        async with self._connect() as conn:
            if active_only:
                async with conn.execute(
                    "SELECT * FROM admins WHERE is_active = 1 ORDER BY role DESC, added_at"
                ) as cur:
                    return [dict(r) for r in await cur.fetchall()]
            async with conn.execute("SELECT * FROM admins ORDER BY role DESC, added_at") as cur:
                return [dict(r) for r in await cur.fetchall()]

    async def is_admin(self, user_id: int) -> bool:
        async with self._connect() as conn:
            async with conn.execute(
                "SELECT 1 FROM admins WHERE user_id = ? AND is_active = 1", (user_id,)
            ) as cur:
                return await cur.fetchone() is not None

    async def is_chief(self, user_id: int) -> bool:
        return user_id in CHIEF_ADMIN_IDS

    async def get_admin_role(self, user_id: int) -> str | None:
        async with self._connect() as conn:
            async with conn.execute(
                "SELECT role FROM admins WHERE user_id = ? AND is_active = 1", (user_id,)
            ) as cur:
                row = await cur.fetchone()
                return row["role"] if row else None

    # ---------------- blocked users ----------------

    async def block_user(
        self,
        user_id: int,
        blocked_by: int,
        reason: str | None = None,
        block_type: str = "temporary",
    ) -> bool:
        now = datetime.utcnow().isoformat()
        auto_unblock = None
        if block_type == "temporary":
            auto_unblock = (datetime.utcnow() + timedelta(days=7)).isoformat()
        try:
            async with self._connect() as conn:
                # Сохраняем флаг previously_blocked, если запись уже есть
                async with conn.execute(
                    "SELECT previously_blocked FROM blocked_users WHERE user_id = ?", (user_id,)
                ) as cur:
                    existing = await cur.fetchone()
                prev_blocked = existing["previously_blocked"] if existing else 0

                await conn.execute(
                    "INSERT OR REPLACE INTO blocked_users "
                    "(user_id, blocked_by, blocked_at, reason, block_type, auto_unblock_at, previously_blocked, is_active) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, 1)",
                    (user_id, blocked_by, now, reason, block_type, auto_unblock, prev_blocked),
                )
                await conn.commit()
                return True
        except Exception:
            logger.exception("Ошибка блокировки пользователя")
            return False

    async def get_block_info(self, user_id: int) -> dict[str, Any] | None:
        async with self._connect() as conn:
            async with conn.execute(
                "SELECT * FROM blocked_users WHERE user_id = ? AND is_active = 1", (user_id,)
            ) as cur:
                row = await cur.fetchone()
                return dict(row) if row else None

    async def unblock_user(self, user_id: int, unblocked_by: int) -> bool:
        now = datetime.utcnow().isoformat()
        try:
            async with self._connect() as conn:
                await conn.execute(
                    "UPDATE blocked_users SET is_active = 0, previously_blocked = 1 WHERE user_id = ?",
                    (user_id,),
                )
                await conn.commit()
                return True
        except Exception:
            logger.exception("Ошибка разблокировки пользователя")
            return False

    async def is_blocked(self, user_id: int) -> bool:
        async with self._connect() as conn:
            async with conn.execute(
                "SELECT block_type, auto_unblock_at, is_active FROM blocked_users WHERE user_id = ?",
                (user_id,),
            ) as cur:
                row = await cur.fetchone()
                if not row:
                    return False
                # Если запись не активна — не заблокирован
                if not row["is_active"]:
                    return False
                # Если временная и срок истёк — авторазблокируем
                if row["block_type"] == "temporary" and row["auto_unblock_at"]:
                    if datetime.utcnow() >= datetime.fromisoformat(row["auto_unblock_at"]):
                        await conn.execute(
                            "UPDATE blocked_users SET is_active = 0, previously_blocked = 1 WHERE user_id = ?",
                            (user_id,),
                        )
                        await conn.commit()
                        return False
                return True

    async def is_previously_blocked(self, user_id: int) -> bool:
        async with self._connect() as conn:
            async with conn.execute(
                "SELECT previously_blocked FROM blocked_users WHERE user_id = ?", (user_id,)
            ) as cur:
                row = await cur.fetchone()
                return bool(row["previously_blocked"]) if row else False

    async def get_blocked_users(self) -> list[dict[str, Any]]:
        async with self._connect() as conn:
            async with conn.execute(
                "SELECT * FROM blocked_users WHERE is_active = 1 ORDER BY blocked_at DESC"
            ) as cur:
                return [dict(r) for r in await cur.fetchall()]

    # ---------------- предупреждения ----------------

    async def add_warning(self, user_id: int) -> int:
        now = datetime.utcnow().isoformat()
        async with self._connect() as conn:
            async with conn.execute(
                "SELECT warning_count, last_warning_at FROM user_warnings WHERE user_id = ?",
                (user_id,),
            ) as cur:
                row = await cur.fetchone()
            if row:
                new_count = row["warning_count"] + 1
                await conn.execute(
                    "UPDATE user_warnings SET warning_count = ?, last_warning_at = ? WHERE user_id = ?",
                    (new_count, now, user_id),
                )
            else:
                new_count = 1
                await conn.execute(
                    "INSERT INTO user_warnings (user_id, warning_count, last_warning_at) VALUES (?, ?, ?)",
                    (user_id, new_count, now),
                )
            await conn.commit()
            return new_count

    async def get_warnings(self, user_id: int) -> int:
        async with self._connect() as conn:
            async with conn.execute(
                "SELECT warning_count FROM user_warnings WHERE user_id = ?", (user_id,)
            ) as cur:
                row = await cur.fetchone()
                return row["warning_count"] if row else 0

    async def clear_warnings(self, user_id: int) -> None:
        async with self._connect() as conn:
            await conn.execute("DELETE FROM user_warnings WHERE user_id = ?", (user_id,))
            await conn.commit()

    # ---------------- анти-спам ----------------

    async def can_send_message(self, user_id: int) -> bool:
        now = datetime.utcnow()
        async with self._connect() as conn:
            async with conn.execute(
                "SELECT count, window_start FROM user_message_stats WHERE user_id = ?",
                (user_id,),
            ) as cur:
                row = await cur.fetchone()
            if not row:
                return True
            window_start = datetime.fromisoformat(row["window_start"])
            # Окно сбрасывается каждую минуту
            if (now - window_start).total_seconds() > 60:
                return True
            return row["count"] < 3

    async def record_message(self, user_id: int) -> None:
        now = datetime.utcnow()
        async with self._connect() as conn:
            async with conn.execute(
                "SELECT count, window_start FROM user_message_stats WHERE user_id = ?",
                (user_id,),
            ) as cur:
                row = await cur.fetchone()
            if not row:
                await conn.execute(
                    "INSERT INTO user_message_stats (user_id, count, window_start) VALUES (?, 1, ?)",
                    (user_id, now.isoformat()),
                )
            else:
                window_start = datetime.fromisoformat(row["window_start"])
                if (now - window_start).total_seconds() > 60:
                    await conn.execute(
                        "UPDATE user_message_stats SET count = 1, window_start = ? WHERE user_id = ?",
                        (now.isoformat(), user_id),
                    )
                else:
                    await conn.execute(
                        "UPDATE user_message_stats SET count = count + 1 WHERE user_id = ?",
                        (user_id,),
                    )
            await conn.commit()

    # ---------------- anonymous messages ----------------

    async def add_anonymous_message(
        self,
        user_id: int,
        message_type: str,
        file_id: str | None,
        text: str | None,
        filtered_word: str | None = None,
    ) -> int:
        now = datetime.utcnow().isoformat()
        async with self._connect() as conn:
            cursor = await conn.execute(
                "INSERT INTO anonymous_messages "
                "(user_id, message_type, file_id, text, created_at, filtered_word) VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, message_type, file_id, text, now, filtered_word),
            )
            await conn.commit()
            return cursor.lastrowid

    # ---------------- правила (user_rules_accepted) ----------------

    async def has_accepted_rules(self, user_id: int) -> bool:
        async with self._connect() as conn:
            async with conn.execute(
                "SELECT 1 FROM user_rules_accepted WHERE user_id = ?", (user_id,)
            ) as cur:
                return await cur.fetchone() is not None

    async def accept_rules(self, user_id: int) -> None:
        now = datetime.utcnow().isoformat()
        async with self._connect() as conn:
            await conn.execute(
                "INSERT OR REPLACE INTO user_rules_accepted (user_id, accepted_at) VALUES (?, ?)",
                (user_id, now),
            )
            await conn.commit()

    # ---------------- технические работы ----------------

    async def get_maintenance_mode(self) -> bool:
        # Режим тех. работ полностью управляется главным администратором
        # через кнопку в админ-панели (настройка в БД), без автопереключателей по времени.
        value = await self.get_setting(MAINTENANCE_MODE_KEY)
        return value == "1"

    async def set_maintenance_mode(self, enabled: bool) -> None:
        await self.set_setting(MAINTENANCE_MODE_KEY, "1" if enabled else "0")

    # ---------------- предложения президенту ----------------

    async def add_proposal(
        self,
        user_id: int,
        text: str,
        status: str = "pending",
        filtered_word: str | None = None,
    ) -> int:
        now = datetime.utcnow().isoformat()
        async with self._connect() as conn:
            cursor = await conn.execute(
                "INSERT INTO president_proposals "
                "(user_id, text, status, filtered_word, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, text, status, filtered_word, now, now),
            )
            await conn.commit()
            return cursor.lastrowid

    async def get_proposal(self, proposal_id: int) -> dict[str, Any] | None:
        async with self._connect() as conn:
            async with conn.execute(
                "SELECT * FROM president_proposals WHERE id = ?", (proposal_id,)
            ) as cur:
                row = await cur.fetchone()
                return dict(row) if row else None

    async def get_user_proposals(self, user_id: int, limit: int = 10) -> list[dict[str, Any]]:
        async with self._connect() as conn:
            async with conn.execute(
                "SELECT * FROM president_proposals WHERE user_id = ? "
                "ORDER BY id DESC LIMIT ?",
                (user_id, limit),
            ) as cur:
                return [dict(r) for r in await cur.fetchall()]

    async def get_active_proposal(self, user_id: int) -> dict[str, Any] | None:
        async with self._connect() as conn:
            async with conn.execute(
                "SELECT * FROM president_proposals WHERE user_id = ? "
                "AND status IN ('pending', 'moderation') ORDER BY id DESC LIMIT 1",
                (user_id,),
            ) as cur:
                row = await cur.fetchone()
                return dict(row) if row else None

    async def update_proposal_status(
        self,
        proposal_id: int,
        status: str,
        decided_by: int | None = None,
    ) -> bool:
        now = datetime.utcnow().isoformat()
        async with self._connect() as conn:
            cursor = await conn.execute(
                "UPDATE president_proposals SET status = ?, decided_by = ?, updated_at = ? "
                "WHERE id = ?",
                (status, decided_by, now, proposal_id),
            )
            await conn.commit()
            return cursor.rowcount > 0

    async def set_proposal_response(self, proposal_id: int, response: str) -> bool:
        now = datetime.utcnow().isoformat()
        async with self._connect() as conn:
            cursor = await conn.execute(
                "UPDATE president_proposals SET admin_response = ?, updated_at = ? WHERE id = ?",
                (response, now, proposal_id),
            )
            await conn.commit()
            return cursor.rowcount > 0

    # ---------------- школьные мероприятия ----------------

    async def add_school_event(
        self,
        title: str,
        description: str | None,
        event_date: str,
        created_by: int,
        photo_id: str | None = None,
    ) -> int:
        now = datetime.utcnow().isoformat()
        async with self._connect() as conn:
            cursor = await conn.execute(
                "INSERT INTO school_events (title, description, event_date, photo_id, created_by, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (title, description, event_date, photo_id, created_by, now),
            )
            await conn.commit()
            return cursor.lastrowid

    async def get_active_school_events(self) -> list[dict[str, Any]]:
        async with self._connect() as conn:
            async with conn.execute(
                "SELECT * FROM school_events WHERE is_active = 1 ORDER BY event_date ASC"
            ) as cur:
                return [dict(r) for r in await cur.fetchall()]

    async def delete_school_event(self, event_id: int) -> bool:
        async with self._connect() as conn:
            cursor = await conn.execute(
                "UPDATE school_events SET is_active = 0 WHERE id = ?", (event_id,)
            )
            await conn.commit()
            return cursor.rowcount > 0

    # ---------------- users (для рассылки) ----------------

    async def add_or_update_user(self, user_id: int, username: str | None = None) -> None:
        now = datetime.utcnow().isoformat()
        async with self._connect() as conn:
            await conn.execute(
                "INSERT INTO users (user_id, username, first_seen, last_seen) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(user_id) DO UPDATE SET username = excluded.username, last_seen = excluded.last_seen",
                (user_id, username, now, now),
            )
            await conn.commit()

    async def get_all_users(self) -> list[int]:
        async with self._connect() as conn:
            async with conn.execute("SELECT user_id FROM users") as cur:
                return [row[0] for row in await cur.fetchall()]

    # ---------------- рассылки ----------------

    async def add_broadcast(
        self,
        text: str,
        prefix: str | None,
        sent_by: int,
        sent_to_channel: bool = False,
        channel_message_id: int | None = None,
    ) -> int:
        now = datetime.utcnow().isoformat()
        async with self._connect() as conn:
            cursor = await conn.execute(
                "INSERT INTO broadcasts (text, prefix, sent_at, sent_by, sent_to_channel, channel_message_id) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (text, prefix, now, sent_by, 1 if sent_to_channel else 0, channel_message_id),
            )
            await conn.commit()
            return cursor.lastrowid

    async def get_broadcasts(self, limit: int = 10) -> list[dict[str, Any]]:
        async with self._connect() as conn:
            async with conn.execute(
                "SELECT * FROM broadcasts ORDER BY sent_at DESC LIMIT ?", (limit,)
            ) as cur:
                return [dict(r) for r in await cur.fetchall()]

    async def delete_broadcast(self, broadcast_id: int) -> bool:
        async with self._connect() as conn:
            cursor = await conn.execute(
                "DELETE FROM broadcasts WHERE id = ?", (broadcast_id,)
            )
            await conn.commit()
            return cursor.rowcount > 0

    async def get_broadcast(self, broadcast_id: int) -> dict[str, Any] | None:
        async with self._connect() as conn:
            async with conn.execute(
                "SELECT * FROM broadcasts WHERE id = ?", (broadcast_id,)
            ) as cur:
                row = await cur.fetchone()
                return dict(row) if row else None

    async def get_unblocked_messages(self) -> list[dict[str, Any]]:
        async with self._connect() as conn:
            async with conn.execute(
                "SELECT * FROM anonymous_messages WHERE is_blocked = 0 ORDER BY created_at DESC"
            ) as cur:
                return [dict(r) for r in await cur.fetchall()]

    async def mark_message_blocked(self, message_id: int) -> None:
        async with self._connect() as conn:
            await conn.execute(
                "UPDATE anonymous_messages SET is_blocked = 1 WHERE id = ?",
                (message_id,),
            )
            await conn.commit()

    async def mark_message_deleted(self, message_id: int) -> None:
        async with self._connect() as conn:
            await conn.execute(
                "UPDATE anonymous_messages SET is_deleted = 1 WHERE id = ?",
                (message_id,),
            )
            await conn.commit()

    async def is_message_deleted(self, message_id: int) -> bool:
        async with self._connect() as conn:
            async with conn.execute(
                "SELECT is_deleted FROM anonymous_messages WHERE id = ?", (message_id,)
            ) as cur:
                row = await cur.fetchone()
                return bool(row["is_deleted"]) if row else False

    async def mark_message_forwarded(self, message_id: int) -> None:
        async with self._connect() as conn:
            await conn.execute(
                "UPDATE anonymous_messages SET is_forwarded = 1 WHERE id = ?",
                (message_id,),
            )
            await conn.commit()

    async def is_message_forwarded(self, message_id: int) -> bool:
        async with self._connect() as conn:
            async with conn.execute(
                "SELECT is_forwarded FROM anonymous_messages WHERE id = ?", (message_id,)
            ) as cur:
                row = await cur.fetchone()
                return bool(row["is_forwarded"]) if row else False

    # ---------------- schedule ----------------

    async def get_setting(self, key: str) -> str | None:
        async with self._connect() as conn:
            async with conn.execute(
                "SELECT value FROM settings WHERE key = ?", (key,)
            ) as cur:
                row = await cur.fetchone()
                return row["value"] if row else None

    async def set_setting(self, key: str, value: str) -> None:
        async with self._connect() as conn:
            await conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
            await conn.commit()

    async def get_last_schedule_post(self) -> dict[str, Any] | None:
        async with self._connect() as conn:
            async with conn.execute(
                "SELECT * FROM schedule_posts ORDER BY posted_at DESC LIMIT 1"
            ) as cur:
                row = await cur.fetchone()
                return dict(row) if row else None

    async def add_schedule_post(
        self, file_id: str, caption: str | None, posted_by: int, next_allowed_at: str
    ) -> int:
        now = datetime.utcnow().isoformat()
        async with self._connect() as conn:
            cursor = await conn.execute(
                "INSERT INTO schedule_posts (file_id, caption, posted_by, posted_at, next_allowed_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (file_id, caption, posted_by, now, next_allowed_at),
            )
            await conn.commit()
            return cursor.lastrowid
