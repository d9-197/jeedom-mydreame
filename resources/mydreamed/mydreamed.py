"""Démon du plugin Jeedom mydreame.

Il tient la connexion au cloud Dreamehome (HTTP + MQTT) avec la couche protocole
de Tasshack/dreame-vacuum (voir dreame/README.md) et dialogue avec Jeedom :
  - Jeedom -> démon : messages JSON sur le socket (bibliothèque jeedomdaemon),
  - démon -> Jeedom : POST JSON sur core/php/jeeMydreame.php.

Phases 1 et 2 : connexion au compte et liste des appareils. Les états des robots
(MQTT) et les actions arrivent dans les phases suivantes.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import sys

from jeedomdaemon.base_daemon import BaseDaemon

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dreame.protocol import DreameVacuumDreameHomeCloudProtocol  # noqa: E402

# Délai minimal entre deux connexions avec les mêmes identifiants : Jeedom
# enregistre chaque clé de configuration séparément et peut envoyer plusieurs
# demandes de connexion à la suite.
LOGIN_DEBOUNCE_S = 30


def mask(value, keep: int = 4) -> str:
    s = str(value)
    return s[:keep] + "*" * max(0, len(s) - keep)


class MyDreameDaemon(BaseDaemon):
    def __init__(self) -> None:
        super().__init__(on_start_cb=self.on_start, on_message_cb=self.on_message, on_stop_cb=self.on_stop)
        self._cloud: DreameVacuumDreameHomeCloudProtocol | None = None
        self._login_fingerprint: str | None = None
        self._login_time = 0.0
        self._login_lock = asyncio.Lock()

    async def on_start(self):
        self._logger.info("Démon mydreame démarré, en attente du compte Dreamehome")

    async def on_message(self, message: dict):
        action = message.get("action")
        if action == "login":
            await self._login(message.get("email", ""), message.get("password", ""), message.get("region", "eu"))
        elif action == "list_devices":
            await self._send_devices()
        else:
            self._logger.warning("Action inconnue : %s", action)

    async def on_stop(self):
        await self._disconnect()

    # ------------------------------------------------------------------ compte

    async def _login(self, email: str, password: str, region: str) -> None:
        if not email or not password:
            await self.send_to_jeedom({"account": {"status": "missing_credentials"}})
            return

        fingerprint = hashlib.sha256(f"{email}\n{password}\n{region}".encode()).hexdigest()
        loop = asyncio.get_running_loop()
        async with self._login_lock:
            if (
                self._cloud is not None
                and fingerprint == self._login_fingerprint
                and loop.time() - self._login_time < LOGIN_DEBOUNCE_S
            ):
                self._logger.debug("Connexion déjà faite il y a moins de %ss, demande ignorée", LOGIN_DEBOUNCE_S)
                return

            await self._disconnect()
            self._logger.info("Connexion au compte %s (région %s)", mask(email), region)
            cloud = DreameVacuumDreameHomeCloudProtocol(email, password, "dreame", region)

            # La couche Tasshack est synchrone (threads) : on l'exécute hors de la boucle asyncio.
            try:
                logged = await loop.run_in_executor(None, cloud.login)
            except Exception as ex:  # noqa: BLE001
                self._logger.error("Erreur pendant la connexion : %s", ex)
                logged = False

            if not logged:
                status = "auth_failed" if cloud.auth_failed else "error"
                self._logger.warning("Connexion refusée (%s)", status)
                await self.send_to_jeedom({"account": {"status": status}})
                return

            self._cloud = cloud
            self._login_fingerprint = fingerprint
            self._login_time = loop.time()

            await self._send_devices()

    async def _send_devices(self) -> None:
        if self._cloud is None:
            await self.send_to_jeedom({"account": {"status": "not_connected"}})
            return
        devices = await asyncio.get_running_loop().run_in_executor(None, self._list_devices)
        self._logger.info("Connecté, %d appareil(s) sur le compte", len(devices))
        await self.send_to_jeedom({"account": {"status": "connected", "devices": devices}})

    def _list_devices(self) -> list[dict]:
        data = self._cloud.get_devices() if self._cloud else None
        records = []
        if isinstance(data, dict):
            records = data.get("page", {}).get("records", []) or []
        devices = []
        for d in records:
            devices.append(
                {
                    "did": str(d.get("did")),
                    "model": d.get("model"),
                    "name": d.get("customName") or (d.get("deviceInfo") or {}).get("displayName"),
                    "online": d.get("online"),
                }
            )
            self._logger.debug("Appareil %s : %s", mask(d.get("did")), d.get("model"))
        return devices

    async def _disconnect(self) -> None:
        if self._cloud is None:
            return
        cloud, self._cloud = self._cloud, None
        self._login_fingerprint = None
        try:
            await asyncio.get_running_loop().run_in_executor(None, cloud.disconnect)
        except Exception as ex:  # noqa: BLE001
            self._logger.debug("Déconnexion : %s", ex)


if __name__ == "__main__":
    MyDreameDaemon().run()
