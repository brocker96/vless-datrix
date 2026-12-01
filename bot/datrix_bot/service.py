"""Бизнес-логика: пробный период, оплаты, продление, бог-аккаунты, синхронизация с Xray."""
from __future__ import annotations

import asyncio
import logging
from typing import Protocol

from .config import Plan, Settings
from .db import DAY, Database, Payment, User, now

log = logging.getLogger(__name__)

# Стадии напоминаний: 1 — осталось 3 дня, 2 — остался день, 3 — подписка закончилась
REMIND_3D, REMIND_1D, EXPIRED = 1, 2, 3


class XrayLike(Protocol):
    async def sync(self, desired: dict[str, str]) -> tuple[int, int]: ...
    def links(self, uuid: str, label: str) -> list[tuple[str, str]]: ...
    def location(self) -> str: ...


class TrialAlreadyUsed(Exception):
    pass


class Service:
    def __init__(self, db: Database, xray: XrayLike, settings: Settings):
        self.db = db
        self.xray = xray
        self.s = settings
        self._sync_lock = asyncio.Lock()

    # ------------------------------------------------------------- sync
    async def sync(self) -> tuple[int, int]:
        async with self._sync_lock:
            users = await self.db.all_users()
            desired = {u.email: u.uuid for u in users if u.is_active()}
            return await self.xray.sync(desired)

    async def _safe_sync(self) -> None:
        # Ошибка Xray не должна терять оплату или бонус: в базе всё уже записано,
        # планировщик повторит синхронизацию через несколько минут.
        try:
            await self.sync()
        except Exception:
            log.exception("Синхронизация с Xray не удалась, повторю позже")

    # ------------------------------------------------------------ users
    async def register(self, tg_id: int, username: str | None, first_name: str | None) -> tuple[User, bool]:
        user, created = await self.db.upsert_user(tg_id, username, first_name)
        if tg_id in self.s.admin_ids and not user.is_god:
            user = await self.db.update_user(tg_id, is_god=1)
            await self._safe_sync()
        return user, created

    def links(self, user: User) -> list[tuple[str, str]]:
        label = " ".join(x for x in (self.s.brand, self.xray.location()) if x)
        return self.xray.links(user.uuid, label)

    async def _extend(self, user: User, days: int, **extra) -> User:
        base = max(now(), user.expires_at)
        return await self.db.update_user(
            user.tg_id, expires_at=base + days * DAY, notified_stage=0, **extra
        )

    async def start_trial(self, tg_id: int) -> User:
        user = await self.db.get_user(tg_id)
        if user is None:
            raise LookupError(tg_id)
        if user.trial_used or user.expires_at or user.is_god:
            raise TrialAlreadyUsed
        user = await self._extend(user, self.s.trial_days, trial_used=1)
        await self._safe_sync()
        return user

    async def grant_days(self, tg_id: int, days: int) -> User:
        user = await self.db.get_user(tg_id)
        if user is None:
            raise LookupError(tg_id)
        if days >= 0:
            user = await self._extend(user, days)
        else:
            user = await self.db.update_user(tg_id, expires_at=max(0, user.expires_at + days * DAY))
        await self._safe_sync()
        return user

    async def set_flag(self, tg_id: int, **flags: int) -> User:
        user = await self.db.update_user(tg_id, **flags)
        await self._safe_sync()
        return user

    async def reset_key(self, tg_id: int) -> User:
        """Новый UUID — старая ссылка перестаёт работать (если ключ утёк)."""
        import uuid as uuidlib

        user = await self.db.update_user(tg_id, uuid=str(uuidlib.uuid4()))
        await self._safe_sync()
        return user

    # --------------------------------------------------------- payments
    async def apply_payment(
        self, tg_id: int, charge_id: str, plan: Plan, stars: int, is_recurring: bool
    ) -> User | None:
        """Зачисляет оплату. None — этот платёж уже был зачислен."""
        if not await self.db.add_payment(tg_id, charge_id, plan.code, stars, is_recurring):
            return None
        user = await self.db.get_user(tg_id)
        if user is None:  # оплатил, ни разу не нажав /start — бывает с пересланным счётом
            user, _ = await self.db.upsert_user(tg_id, None, None)
        extra = {"sub_charge_id": charge_id} if plan.recurring else {}
        user = await self._extend(user, plan.days, **extra)
        await self._safe_sync()
        return user

    async def subscription_cancelled(self, tg_id: int) -> User:
        return await self.db.update_user(tg_id, sub_charge_id=None)

    async def refund(self, payment: Payment) -> User:
        await self.db.mark_refunded(payment.charge_id)
        user = await self.db.get_user(payment.tg_id)
        assert user
        plan = self.s.plan(payment.plan)
        days = plan.days if plan else 0
        fields: dict = {"expires_at": max(now(), user.expires_at - days * DAY)}
        if user.sub_charge_id == payment.charge_id:
            fields["sub_charge_id"] = None
        user = await self.db.update_user(user.tg_id, **fields)
        await self._safe_sync()
        return user

    # ---------------------------------------------------------- reminders
    async def due_reminders(self, at: int | None = None) -> list[tuple[User, int]]:
        at = now() if at is None else at
        due: list[tuple[User, int]] = []
        for user in await self.db.all_users():
            if user.is_god or user.banned or user.expires_at == 0:
                continue
            left = user.expires_at - at
            if not user.is_active(at):
                stage = EXPIRED
            elif user.sub_charge_id:
                continue  # Telegram продлит сам, не пугаем человека
            elif left <= DAY:
                stage = REMIND_1D
            elif left <= 3 * DAY:
                stage = REMIND_3D
            else:
                continue
            if stage > user.notified_stage:
                user = await self.db.update_user(user.tg_id, notified_stage=stage)
                due.append((user, stage))
        return due
