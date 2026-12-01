"""Управление клиентами Xray на этом сервере.

Источник правды — база бота. Бот управляет только клиентами с email вида tg<id>;
клиентов, созданных руками через datrix-vless (например main), не трогает.

Изменения применяются вживую через Xray API (без обрыва соединений у остальных),
а если API недоступен — перезапуском сервиса. Конфиг на диске всегда обновляется,
чтобы после перезагрузки сервера всё было так же.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import tempfile
from pathlib import Path
from urllib.parse import quote

from .config import Settings, read_env_file

log = logging.getLogger(__name__)

FLOW = "xtls-rprx-vision"
_MANAGED = re.compile(r"^tg\d+$")


class XrayError(RuntimeError):
    pass


def is_managed(email: str) -> bool:
    return bool(_MANAGED.match(email or ""))


class XrayManager:
    def __init__(self, settings: Settings):
        self.s = settings
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------- helpers
    async def _run(self, *args: str) -> tuple[int, str]:
        proc = await asyncio.create_subprocess_exec(
            *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
        )
        out, _ = await proc.communicate()
        return proc.returncode or 0, out.decode(errors="replace")

    def _load(self) -> dict:
        return json.loads(self.s.xray_config.read_text())

    def _inbounds(self, cfg: dict) -> list[dict]:
        """Все VLESS-входы (основной TCP и запасной XHTTP) — человек должен быть в каждом."""
        found = [ib for ib in cfg.get("inbounds", []) if ib.get("protocol") == "vless" and ib.get("tag")]
        if not found:
            raise XrayError("В конфиге Xray нет VLESS-входов — запусти datrix-vless install")
        return found

    @staticmethod
    def _client(email: str, uuid: str, inbound: dict) -> dict:
        network = (inbound.get("streamSettings") or {}).get("network", "tcp")
        client = {"id": uuid, "email": email}
        if network in ("tcp", "raw"):
            client["flow"] = FLOW  # Vision работает только поверх TCP
        return client

    async def _write_validated(self, cfg: dict) -> None:
        path = self.s.xray_config
        # .json обязательно: по расширению Xray определяет формат конфига
        fd, tmp = tempfile.mkstemp(suffix=".json", dir=path.parent)
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(cfg, f, indent=2, ensure_ascii=False)
            os.chmod(tmp, 0o644)  # Xray работает не от root и должен читать конфиг
            rc, out = await self._run(self.s.xray_bin, "run", "-test", "-config", tmp)
            if rc != 0:
                raise XrayError(f"Xray забраковал конфиг:\n{out}")
            if path.exists():
                path.with_suffix(".json.bak").write_bytes(path.read_bytes())
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    async def restart(self) -> None:
        rc, out = await self._run("systemctl", "restart", "xray")
        if rc != 0:
            raise XrayError(f"Не удалось перезапустить xray:\n{out}")

    # ---------------------------------------------------------------- API
    async def ensure_api(self) -> bool:
        """Включает Xray API и статистику, если их нет. True — конфиг поменялся."""
        cfg = self._load()
        changed = False
        api = cfg.get("api") or {}
        if api.get("listen") != self.s.xray_api or "HandlerService" not in api.get("services", []):
            cfg["api"] = {
                "tag": "api",
                "listen": self.s.xray_api,
                "services": ["HandlerService", "StatsService"],
            }
            changed = True
        if "stats" not in cfg:
            cfg["stats"] = {}
            changed = True
        level = cfg.setdefault("policy", {}).setdefault("levels", {}).setdefault("0", {})
        for key in ("statsUserUplink", "statsUserDownlink"):
            if level.get(key) is not True:
                level[key] = True
                changed = True
        if changed:
            log.info("Включаю Xray API на %s", self.s.xray_api)
            await self._write_validated(cfg)
            await self.restart()
        return changed

    async def _apply_live(self, removed: list[str], added: dict[str, str], inbound: dict) -> bool:
        server = f"--server={self.s.xray_api}"
        if removed:
            rc, out = await self._run(
                self.s.xray_bin, "api", "rmu", server, f"-tag={inbound['tag']}", *removed
            )
            if rc != 0:
                log.warning("xray api rmu: %s", out.strip())
                return False
        if added:
            part = json.loads(json.dumps(inbound))
            part["settings"]["clients"] = [self._client(e, u, inbound) for e, u in added.items()]
            fd, tmp = tempfile.mkstemp(suffix=".json")
            try:
                with os.fdopen(fd, "w") as f:
                    json.dump({"inbounds": [part]}, f)
                rc, out = await self._run(self.s.xray_bin, "api", "adu", server, tmp)
            finally:
                os.unlink(tmp)
            if rc != 0:
                log.warning("xray api adu: %s", out.strip())
                return False
        return True

    async def sync(self, desired: dict[str, str]) -> tuple[int, int]:
        """Приводит клиентов tg* в Xray к desired {email: uuid}. Возвращает (добавлено, удалено)."""
        async with self._lock:
            cfg = self._load()
            changes: list[tuple[dict, list[str], dict[str, str]]] = []
            for inbound in self._inbounds(cfg):
                clients = inbound.setdefault("settings", {}).setdefault("clients", [])
                current = {c["email"]: c["id"] for c in clients if is_managed(c.get("email", ""))}
                removed = [e for e, u in current.items() if desired.get(e) != u]
                added = {e: u for e, u in desired.items() if current.get(e) != u}
                if removed or added:
                    inbound["settings"]["clients"] = [
                        c for c in clients if not is_managed(c.get("email", ""))
                    ] + [self._client(e, u, inbound) for e, u in sorted(desired.items())]
                    changes.append((inbound, removed, added))
            if not changes:
                return 0, 0
            await self._write_validated(cfg)
            live_ok = True
            for inbound, removed, added in changes:
                if live_ok:
                    live_ok = await self._apply_live(removed, added, inbound)
            if not live_ok:
                log.info("API не сработал — перезапускаю Xray")
                await self.restart()
            n_added = len(set().union(*(a for _, _, a in changes)))
            n_removed = len(set().union(*(r for _, r, _ in changes)))
            log.info("Xray: +%d -%d клиентов", n_added, n_removed)
            return n_added, n_removed

    # --------------------------------------------------------------- links
    def links(self, uuid: str, label: str) -> list[tuple[str, str]]:
        """[(название, ссылка)]: основная и, если включена, запасная XHTTP."""
        env = read_env_file(self.s.server_env)
        missing = [k for k in ("SERVER_ADDR", "PORT", "SNI", "PUBLIC_KEY", "SHORT_ID") if not env.get(k)]
        if missing:
            raise XrayError(f"В {self.s.server_env} нет {', '.join(missing)} — запусти datrix-vless install")
        host = env["SERVER_ADDR"]
        if ":" in host:
            host = f"[{host}]"
        reality = f"security=reality&sni={env['SNI']}&fp=chrome&pbk={env['PUBLIC_KEY']}&sid={env['SHORT_ID']}"
        result = [(
            "Основной",
            f"vless://{uuid}@{host}:{env['PORT']}?encryption=none&flow={FLOW}&{reality}"
            f"&type=tcp&headerType=none#{quote(label)}",
        )]
        xport, xpath = env.get("XHTTP_PORT", "0"), env.get("XHTTP_PATH", "")
        if xport not in ("", "0") and xpath:
            result.append((
                "Запасной (XHTTP)",
                f"vless://{uuid}@{host}:{xport}?encryption=none&{reality}"
                f"&type=xhttp&path={quote(xpath, safe='')}&mode=auto#{quote(label + ' XHTTP')}",
            ))
        return result

    def location(self) -> str:
        return read_env_file(self.s.server_env).get("LOCATION", "")
