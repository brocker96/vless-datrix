from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from .config import Settings
from .db import User
from .texts import days_word


def main_menu(user: User, s: Settings) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    if not user.trial_used and not user.expires_at and not user.is_god:
        kb.button(text=f"🎁 Попробовать бесплатно · {days_word(s.trial_days)}", callback_data="trial")
    kb.button(text="🔑 Мой VPN", callback_data="vpn")
    if not user.is_god:
        kb.button(text="💳 Купить / продлить", callback_data="buy")
    kb.button(text="📲 Как подключить", callback_data="howto")
    if s.support:
        kb.button(text="🆘 Поддержка", url=f"https://t.me/{s.support}")
    kb.adjust(1)
    return kb.as_markup()


def vpn_menu(user: User) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="📷 QR-код", callback_data="qr")
    kb.button(text="📲 Как подключить", callback_data="howto")
    if user.sub_charge_id and not user.is_god:
        kb.button(text="✖️ Отключить автопродление", callback_data="cancel_sub")
    kb.button(text="« Меню", callback_data="menu")
    kb.adjust(2, 1, 1)
    return kb.as_markup()


def plans(s: Settings) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for p in s.plans:
        kb.button(text=f"{p.title} — {p.stars} ⭐", callback_data=f"buy:{p.code}")
    kb.button(text="« Меню", callback_data="menu")
    kb.adjust(1)
    return kb.as_markup()


def pay_link(url: str, stars: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=f"Оплатить {stars} ⭐", url=url)
    return kb.as_markup()


def buy_button() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="💳 Продлить", callback_data="buy")
    return kb.as_markup()


def back() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="« Меню", callback_data="menu")
    return kb.as_markup()
