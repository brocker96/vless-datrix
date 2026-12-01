import asyncio
import json
from dataclasses import replace
from pathlib import Path

import pytest

from datrix_bot.config import Plan, Settings, read_env_file
from datrix_bot.db import DAY, Database, now
from datrix_bot.service import EXPIRED, REMIND_1D, REMIND_3D, Service, TrialAlreadyUsed
from datrix_bot.texts import days_word
from datrix_bot.xray import XrayManager, is_managed

MONTH = Plan("month", "1 месяц", 30, 99, recurring=True)
YEAR = Plan("year", "12 месяцев", 365, 899)


def make_settings(tmp: Path, **kw) -> Settings:
    base = Settings(
        bot_token="x", admin_ids=frozenset({1}), brand="Datrix", support="", timezone="UTC",
        db_path=tmp / "bot.db", trial_days=3, plans=(MONTH, YEAR),
        xray_bin="xray", xray_config=tmp / "config.json", xray_api="127.0.0.1:10085",
        server_env=tmp / "server.env",
    )
    return replace(base, **kw)


class FakeXray:
    def __init__(self):
        self.desired: dict[str, str] = {}
        self.fail = False

    async def sync(self, desired):
        if self.fail:
            raise RuntimeError("xray down")
        self.desired = dict(desired)
        return len(desired), 0

    def links(self, uuid, label):
        return [("Основной", f"vless://{uuid}#{label}")]

    def location(self):
        return "WAW-1"


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def env(tmp_path):
    """Запускает async-тест с готовым Service и закрывает базу после него."""
    def runner(body):
        async def go():
            s = make_settings(tmp_path)
            db = Database(s.db_path)
            await db.connect()
            try:
                await body(Service(db, FakeXray(), s))
            finally:
                await db.close()
        asyncio.run(go())
    return runner


def test_days_word():
    assert [days_word(n) for n in (1, 2, 5, 11, 21, 22, 365)] == [
        "1 день", "2 дня", "5 дней", "11 дней", "21 день", "22 дня", "365 дней"]


def test_admin_becomes_god_and_gets_access(env):
    async def go(svc):
        admin, created = await svc.register(1, "boss", "Boss")
        assert created and admin.is_god and admin.is_active()
        user, _ = await svc.register(2, "u", "U")
        assert not user.is_god and not user.is_active()
        await svc.sync()
        assert set(svc.xray.desired) == {"tg1"}
    env(go)


def test_trial_once(env):
    async def go(svc):
        await svc.register(2, None, "U")
        user = await svc.start_trial(2)
        assert user.is_active() and 3 * DAY - 5 < user.expires_at - now() <= 3 * DAY
        assert "tg2" in svc.xray.desired
        with pytest.raises(TrialAlreadyUsed):
            await svc.start_trial(2)
    env(go)


def test_payment_extends_and_is_idempotent(env):
    async def go(svc):
        await svc.register(2, None, "U")
        await svc.start_trial(2)
        u = await svc.apply_payment(2, "ch1", YEAR, 899, False)
        assert u.expires_at - now() > 367 * DAY  # пробные дни не сгорели
        assert await svc.apply_payment(2, "ch1", YEAR, 899, False) is None  # дубль
        u2 = await svc.db.get_user(2)
        assert u2.expires_at == u.expires_at
    env(go)


def test_subscription_grace_and_refund(env):
    async def go(svc):
        await svc.register(3, None, "S")
        u = await svc.apply_payment(3, "sub1", MONTH, 99, True)
        assert u.sub_charge_id == "sub1"
        # через 30 дней и 1 час платёж ещё не пришёл — доступ держим (grace)
        assert u.is_active(u.expires_at + 3600)
        assert not u.is_active(u.expires_at + DAY + 1)
        u = await svc.refund(await svc.db.get_payment("sub1"))
        assert u.sub_charge_id is None and not u.is_active(now() + 1)
        assert (await svc.db.get_payment("sub1")).refunded
    env(go)


def test_payment_saved_even_if_xray_fails(env):
    async def go(svc):
        svc.xray.fail = True
        await svc.register(4, None, "X")
        u = await svc.apply_payment(4, "c4", YEAR, 899, False)
        assert u.is_active()
    env(go)


def test_reminders(env):
    async def go(svc):
        await svc.register(5, None, "R")
        await svc.grant_days(5, 2)  # осталось 2 дня
        stages = [st for u, st in await svc.due_reminders() if u.tg_id == 5]
        assert stages == [REMIND_3D]
        assert await svc.due_reminders() == []  # второй раз не шлём
        u = await svc.db.get_user(5)
        stages = [st for _, st in await svc.due_reminders(u.expires_at - 3600)]
        assert stages == [REMIND_1D]
        stages = [st for _, st in await svc.due_reminders(u.expires_at + 1)]
        assert stages == [EXPIRED]
        # продление сбрасывает напоминания
        u = await svc.grant_days(5, 30)
        assert u.notified_stage == 0
    env(go)


def test_ban_removes_access(env):
    async def go(svc):
        await svc.register(6, None, "B")
        await svc.grant_days(6, 10)
        assert "tg6" in svc.xray.desired
        await svc.set_flag(6, banned=1)
        assert "tg6" not in svc.xray.desired
    env(go)


def test_find_user(env):
    async def go(svc):
        await svc.register(7, "Masha", "M")
        assert (await svc.db.find_user("@masha")).tg_id == 7
        assert (await svc.db.find_user("7")).tg_id == 7
        assert await svc.db.find_user("@nobody") is None
    env(go)


# ------------------------------------------------------------------ xray
BASE_CONFIG = {
    "log": {"loglevel": "warning"},
    "inbounds": [{
        "tag": "vless-reality", "port": 443, "protocol": "vless",
        "settings": {"clients": [{"id": "keep-me", "email": "main", "flow": "xtls-rprx-vision"}],
                     "decryption": "none"},
        "streamSettings": {"network": "tcp", "security": "reality"},
    }],
    "outbounds": [{"protocol": "freedom"}],
}


class RecordingXray(XrayManager):
    def __init__(self, settings, api_ok=True):
        super().__init__(settings)
        self.calls: list[tuple[str, ...]] = []
        self.api_ok = api_ok

    async def _run(self, *args):
        self.calls.append(args)
        if args[:2] == ("xray", "api"):
            return (0 if self.api_ok else 1), ""
        return 0, ""


def test_xray_sync_keeps_manual_clients(tmp_path):
    s = make_settings(tmp_path)
    s.xray_config.write_text(json.dumps(BASE_CONFIG))
    x = RecordingXray(s)

    async def go():
        assert await x.sync({"tg1": "u1", "tg2": "u2"}) == (2, 0)
        clients = json.loads(s.xray_config.read_text())["inbounds"][0]["settings"]["clients"]
        assert [c["email"] for c in clients] == ["main", "tg1", "tg2"]
        assert any(c[:3] == ("xray", "api", "adu") for c in x.calls)
        assert not any(c[0] == "systemctl" for c in x.calls)  # вживую, без рестарта
        x.calls.clear()
        assert await x.sync({"tg2": "u2"}) == (0, 1)
        rmu = [c for c in x.calls if c[:3] == ("xray", "api", "rmu")]
        assert rmu and rmu[0][-1] == "tg1"
        assert await x.sync({"tg2": "u2"}) == (0, 0)  # ничего не поменялось
    run(go())
    assert is_managed("tg123") and not is_managed("main") and not is_managed("tgx")


def test_xray_falls_back_to_restart(tmp_path):
    s = make_settings(tmp_path)
    s.xray_config.write_text(json.dumps(BASE_CONFIG))
    x = RecordingXray(s, api_ok=False)
    run(x.sync({"tg1": "u1"}))
    assert ("systemctl", "restart", "xray") in x.calls


def test_ensure_api(tmp_path):
    s = make_settings(tmp_path)
    s.xray_config.write_text(json.dumps(BASE_CONFIG))
    x = RecordingXray(s)
    assert run(x.ensure_api()) is True
    cfg = json.loads(s.xray_config.read_text())
    assert cfg["api"]["listen"] == "127.0.0.1:10085" and "stats" in cfg
    assert cfg["policy"]["levels"]["0"]["statsUserUplink"] is True
    assert run(x.ensure_api()) is False


def test_link_from_server_env(tmp_path):
    s = make_settings(tmp_path)
    s.server_env.write_text(
        "PORT='443'\nSNI='www.microsoft.com'\nSERVER_ADDR='51.75.59.186'\n"
        "LOCATION='WAW-1'\nPUBLIC_KEY='pub'\nSHORT_ID='abcd'\nPRIVATE_KEY='secret'\n")
    assert read_env_file(s.server_env)["LOCATION"] == "WAW-1"
    links = XrayManager(s).links("uuid-1", "Datrix WAW-1")
    assert len(links) == 1  # без XHTTP в server.env — только основной
    link = links[0][1]
    assert link.startswith("vless://uuid-1@51.75.59.186:443?")
    assert "pbk=pub&sid=abcd" in link and link.endswith("#Datrix%20WAW-1")
    assert "secret" not in link
    with s.server_env.open("a") as f:
        f.write("XHTTP_PORT='8443'\nXHTTP_PATH='/abc'\n")
    title, xlink = XrayManager(s).links("uuid-1", "Datrix WAW-1")[1]
    assert "XHTTP" in title
    assert xlink.startswith("vless://uuid-1@51.75.59.186:8443?") and "type=xhttp&path=%2Fabc&mode=auto" in xlink
    assert "flow=" not in xlink


def test_xray_sync_both_inbounds(tmp_path):
    s = make_settings(tmp_path)
    cfg = json.loads(json.dumps(BASE_CONFIG))
    cfg["inbounds"].append({
        "tag": "vless-xhttp", "port": 8443, "protocol": "vless",
        "settings": {"clients": [{"id": "keep-me", "email": "main"}], "decryption": "none"},
        "streamSettings": {"network": "xhttp", "security": "reality"},
    })
    s.xray_config.write_text(json.dumps(cfg))
    x = RecordingXray(s)
    assert run(x.sync({"tg1": "u1"})) == (1, 0)
    tcp, xh = json.loads(s.xray_config.read_text())["inbounds"]
    assert {"id": "u1", "email": "tg1", "flow": "xtls-rprx-vision"} in tcp["settings"]["clients"]
    assert {"id": "u1", "email": "tg1"} in xh["settings"]["clients"]  # без flow
    assert [c["email"] for c in xh["settings"]["clients"]] == ["main", "tg1"]
    assert sum(c[:3] == ("xray", "api", "adu") for c in x.calls) == 2
    x.calls.clear()
    assert run(x.sync({})) == (0, 1)
    tags = sorted(c[4] for c in x.calls if c[:3] == ("xray", "api", "rmu"))
    assert tags == ["-tag=vless-reality", "-tag=vless-xhttp"]
