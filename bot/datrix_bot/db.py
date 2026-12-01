"""SQLite-хранилище пользователей и платежей."""
from __future__ import annotations

import time
import uuid as uuidlib
from dataclasses import dataclass
from pathlib import Path

import aiosqlite

DAY = 86400
# Подписка продлевается Telegram'ом в момент окончания периода — даём сутки запаса,
# чтобы человек не остался без VPN, пока придёт платёж.
SUB_GRACE = DAY

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    tg_id          INTEGER PRIMARY KEY,
    username       TEXT,
    first_name     TEXT,
    uuid           TEXT    NOT NULL UNIQUE,
    created_at     INTEGER NOT NULL,
    expires_at     INTEGER NOT NULL DEFAULT 0,
    is_god         INTEGER NOT NULL DEFAULT 0,
    trial_used     INTEGER NOT NULL DEFAULT 0,
    banned         INTEGER NOT NULL DEFAULT 0,
    notified_stage INTEGER NOT NULL DEFAULT 0,
    sub_charge_id  TEXT
);
CREATE TABLE IF NOT EXISTS payments (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    tg_id        INTEGER NOT NULL,
    charge_id    TEXT    NOT NULL UNIQUE,
    plan         TEXT    NOT NULL,
    stars        INTEGER NOT NULL,
    is_recurring INTEGER NOT NULL DEFAULT 0,
    created_at   INTEGER NOT NULL,
    refunded     INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS payments_tg ON payments(tg_id);
"""

_USER_FIELDS = {
    "username", "first_name", "uuid", "expires_at", "is_god", "trial_used",
    "banned", "notified_stage", "sub_charge_id",
}


def now() -> int:
    return int(time.time())


@dataclass(frozen=True)
class User:
    tg_id: int
    username: str | None
    first_name: str | None
    uuid: str
    created_at: int
    expires_at: int
    is_god: bool
    trial_used: bool
    banned: bool
    notified_stage: int
    sub_charge_id: str | None

    @property
    def email(self) -> str:
        """Метка клиента в Xray. Префикс tg = клиентом управляет бот."""
        return f"tg{self.tg_id}"

    def is_active(self, at: int | None = None) -> bool:
        at = now() if at is None else at
        if self.banned:
            return False
        if self.is_god:
            return True
        grace = SUB_GRACE if self.sub_charge_id else 0
        return self.expires_at + grace > at

    @property
    def display(self) -> str:
        return f"@{self.username}" if self.username else (self.first_name or str(self.tg_id))


@dataclass(frozen=True)
class Payment:
    id: int
    tg_id: int
    charge_id: str
    plan: str
    stars: int
    is_recurring: bool
    created_at: int
    refunded: bool


def _user(row: aiosqlite.Row) -> User:
    return User(
        tg_id=row["tg_id"], username=row["username"], first_name=row["first_name"],
        uuid=row["uuid"], created_at=row["created_at"], expires_at=row["expires_at"],
        is_god=bool(row["is_god"]), trial_used=bool(row["trial_used"]),
        banned=bool(row["banned"]), notified_stage=row["notified_stage"],
        sub_charge_id=row["sub_charge_id"],
    )


def _payment(row: aiosqlite.Row) -> Payment:
    return Payment(
        id=row["id"], tg_id=row["tg_id"], charge_id=row["charge_id"], plan=row["plan"],
        stars=row["stars"], is_recurring=bool(row["is_recurring"]),
        created_at=row["created_at"], refunded=bool(row["refunded"]),
    )


class Database:
    def __init__(self, path: Path):
        self.path = path
        self._conn: aiosqlite.Connection | None = None

    @property
    def conn(self) -> aiosqlite.Connection:
        assert self._conn is not None, "Database.connect() не вызван"
        return self._conn

    async def connect(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA journal_mode=WAL")
        await self._conn.executescript(SCHEMA)
        await self._conn.commit()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    # ---------------------------------------------------------------- users
    async def get_user(self, tg_id: int) -> User | None:
        async with self.conn.execute("SELECT * FROM users WHERE tg_id = ?", (tg_id,)) as cur:
            row = await cur.fetchone()
        return _user(row) if row else None

    async def find_user(self, query: str) -> User | None:
        """По Telegram ID или @username."""
        q = query.strip().lstrip("@")
        if q.isdigit():
            return await self.get_user(int(q))
        async with self.conn.execute(
            "SELECT * FROM users WHERE lower(username) = lower(?)", (q,)
        ) as cur:
            row = await cur.fetchone()
        return _user(row) if row else None

    async def upsert_user(
        self, tg_id: int, username: str | None, first_name: str | None
    ) -> tuple[User, bool]:
        existing = await self.get_user(tg_id)
        if existing:
            if (existing.username, existing.first_name) != (username, first_name):
                existing = await self.update_user(tg_id, username=username, first_name=first_name)
            return existing, False
        await self.conn.execute(
            "INSERT INTO users (tg_id, username, first_name, uuid, created_at) VALUES (?, ?, ?, ?, ?)",
            (tg_id, username, first_name, str(uuidlib.uuid4()), now()),
        )
        await self.conn.commit()
        user = await self.get_user(tg_id)
        assert user
        return user, True

    async def update_user(self, tg_id: int, **fields) -> User:
        bad = set(fields) - _USER_FIELDS
        if bad:
            raise ValueError(f"Неизвестные поля: {bad}")
        cols = ", ".join(f"{k} = ?" for k in fields)
        await self.conn.execute(
            f"UPDATE users SET {cols} WHERE tg_id = ?", (*fields.values(), tg_id)
        )
        await self.conn.commit()
        user = await self.get_user(tg_id)
        if user is None:
            raise LookupError(tg_id)
        return user

    async def all_users(self) -> list[User]:
        async with self.conn.execute("SELECT * FROM users ORDER BY created_at") as cur:
            return [_user(r) for r in await cur.fetchall()]

    # ------------------------------------------------------------- payments
    async def add_payment(
        self, tg_id: int, charge_id: str, plan: str, stars: int, is_recurring: bool
    ) -> bool:
        """False, если платёж с таким charge_id уже был (Telegram может прислать дубль)."""
        try:
            await self.conn.execute(
                "INSERT INTO payments (tg_id, charge_id, plan, stars, is_recurring, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (tg_id, charge_id, plan, stars, int(is_recurring), now()),
            )
        except aiosqlite.IntegrityError:
            return False
        await self.conn.commit()
        return True

    async def get_payment(self, charge_id: str) -> Payment | None:
        async with self.conn.execute(
            "SELECT * FROM payments WHERE charge_id = ?", (charge_id,)
        ) as cur:
            row = await cur.fetchone()
        return _payment(row) if row else None

    async def user_payments(self, tg_id: int, limit: int = 5) -> list[Payment]:
        async with self.conn.execute(
            "SELECT * FROM payments WHERE tg_id = ? ORDER BY id DESC LIMIT ?", (tg_id, limit)
        ) as cur:
            return [_payment(r) for r in await cur.fetchall()]

    async def mark_refunded(self, charge_id: str) -> None:
        await self.conn.execute("UPDATE payments SET refunded = 1 WHERE charge_id = ?", (charge_id,))
        await self.conn.commit()

    async def payer_ids(self) -> set[int]:
        async with self.conn.execute("SELECT DISTINCT tg_id FROM payments WHERE refunded = 0") as cur:
            return {r[0] for r in await cur.fetchall()}

    async def payment_stats(self, since: int = 0) -> tuple[int, int]:
        """(количество платежей, сумма звёзд) без возвратов."""
        async with self.conn.execute(
            "SELECT count(*), coalesce(sum(stars), 0) FROM payments"
            " WHERE refunded = 0 AND created_at >= ?", (since,)
        ) as cur:
            count, total = await cur.fetchone()
        return count, total
