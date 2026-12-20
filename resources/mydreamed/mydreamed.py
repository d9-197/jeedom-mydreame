"""Démon du plugin Jeedom mydreame.

Il tient la connexion au cloud Dreamehome (HTTP + MQTT) avec la couche protocole
de Tasshack/dreame-vacuum (voir dreame/README.md) et dialogue avec Jeedom :
  - Jeedom -> démon : messages JSON sur le socket (bibliothèque jeedomdaemon),
  - démon -> Jeedom : POST JSON sur core/php/jeeMydreame.php.

Messages envoyés à Jeedom :
  {"account": {"status": ..., "devices": [...]}}
  {"devices": {"<did>": {"battery": 100, "state": 13, "state_name": "CHARGING_COMPLETED", ...}}}
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import sys
from enum import IntEnum

from jeedomdaemon.base_daemon import BaseDaemon

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dreame.protocol import DreameVacuumDreameHomeCloudProtocol  # noqa: E402
from dreame.types import (  # noqa: E402
    DreameVacuumChargingStatus,
    DreameVacuumErrorCode,
    DreameVacuumState,
    DreameVacuumStatus,
    DreameVacuumSuctionLevel,
    DreameVacuumWaterVolume,
)

# Délai minimal entre deux connexions avec les mêmes identifiants : Jeedom
# enregistre chaque clé de configuration séparément et peut envoyer plusieurs
# demandes de connexion à la suite.
LOGIN_DEBOUNCE_S = 30
# Relecture complète des propriétés, en plus des événements MQTT.
POLL_INTERVAL_S = 600

# (siid, piid) -> (clé envoyée à Jeedom, enum Tasshack pour le libellé ou None)
# Identifiants MIoT tirés de dreame/types.py (DreameVacuumProperty).
PROPERTIES: dict[tuple[int, int], tuple[str, type[IntEnum] | None]] = {
    (2, 1): ("state", DreameVacuumState),
    (2, 2): ("error", DreameVacuumErrorCode),
    (3, 1): ("battery", None),
    (3, 2): ("charging_status", DreameVacuumChargingStatus),
    (4, 1): ("status", DreameVacuumStatus),
    (4, 2): ("cleaning_time", None),
    (4, 3): ("cleaned_area", None),
    (4, 4): ("suction_level", DreameVacuumSuctionLevel),
    (4, 5): ("water_volume", DreameVacuumWaterVolume),
    (9, 2): ("main_brush_left", None),
    (10, 2): ("side_brush_left", None),
    (11, 1): ("filter_left", None),
}


def mask(value, keep: int = 4) -> str:
    s = str(value)
    return s[:keep] + "*" * max(0, len(s) - keep)


def enum_name(enum: type[IntEnum], value) -> str:
    try:
        return enum(int(value)).name
    except (ValueError, TypeError):
        return "UNKNOWN"


class Robot:
    """Un robot suivi : sa session cloud (HTTP + MQTT) et sa tâche de relecture."""

    def __init__(self, did: str, model: str, cloud: DreameVacuumDreameHomeCloudProtocol) -> None:
        self.did = did
        self.model = model
        self.cloud = cloud
        self.poll_task: asyncio.Task | None = None


class MyDreameDaemon(BaseDaemon):
    def __init__(self) -> None:
        super().__init__(on_start_cb=self.on_start, on_message_cb=self.on_message, on_stop_cb=self.on_stop)
        self._cloud: DreameVacuumDreameHomeCloudProtocol | None = None
        self._credentials: tuple[str, str, str] | None = None
        self._login_fingerprint: str | None = None
        self._login_time = 0.0
        self._login_lock = asyncio.Lock()
        self._robots: dict[str, Robot] = {}

    async def on_start(self):
        self._logger.info("Démon mydreame démarré, en attente du compte Dreamehome")

    async def on_message(self, message: dict):
        action = message.get("action")
        if action == "login":
            await self._login(message.get("email", ""), message.get("password", ""), message.get("region", "eu"))
        elif action == "list_devices":
            await self._send_devices()
        elif action in ("action", "set_property"):
            robot = self._robots.get(str(message.get("did", "")))
            if robot is None:
                self._logger.warning("Commande pour un robot non suivi : %s", mask(message.get("did")))
            elif action == "action":
                await self._call_action(robot, int(message["siid"]), int(message["aiid"]), message.get("in") or [])
            else:
                await self._set_property(robot, int(message["siid"]), int(message["piid"]), message.get("value"))
        elif action == "refresh":
            robot = self._robots.get(str(message.get("did", "")))
            if robot is not None:
                await self._read_properties(robot)
            else:
                self._logger.warning("Rafraîchissement demandé pour un robot non suivi : %s", mask(message.get("did")))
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
            self._credentials = (email, password, region)
            self._login_fingerprint = fingerprint
            self._login_time = loop.time()

            devices = await self._send_devices()
            for device in devices:
                if ".vacuum." in str(device.get("model", "")):
                    await self._watch(device["did"], device["model"])

    async def _send_devices(self) -> list[dict]:
        if self._cloud is None:
            await self.send_to_jeedom({"account": {"status": "not_connected"}})
            return []
        devices = await asyncio.get_running_loop().run_in_executor(None, self._list_devices)
        self._logger.info("Connecté, %d appareil(s) sur le compte", len(devices))
        await self.send_to_jeedom({"account": {"status": "connected", "devices": devices}})
        for device in devices:
            await self.add_change(f"devices::{device['did']}::online", bool(device.get("online")))
        return devices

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

    # ------------------------------------------------------------------ robots

    async def _watch(self, did: str, model: str) -> None:
        """Ouvre la session MQTT d'un robot, lit ses propriétés et lance la relecture périodique."""
        if did in self._robots or self._credentials is None:
            return
        loop = asyncio.get_running_loop()

        # Le premier robot réutilise la session du compte. Les suivants ouvrent leur
        # propre session (Tasshack gère un robot par session MQTT) avec le mot de passe,
        # pour ne pas partager un même refresh token entre deux sessions.
        if not any(r.cloud is self._cloud for r in self._robots.values()):
            cloud = self._cloud
        else:
            email, password, region = self._credentials
            cloud = DreameVacuumDreameHomeCloudProtocol(email, password, "dreame", region)
            if not await loop.run_in_executor(None, cloud.login):
                self._logger.error("Connexion impossible pour le robot %s", mask(did))
                return

        robot = Robot(did, model, cloud)
        self._robots[did] = robot
        cloud._did = did  # même usage que Tasshack (device.py)

        def on_message(data) -> None:  # appelé depuis un thread de paho-mqtt
            asyncio.run_coroutine_threadsafe(self._on_mqtt(robot, data), loop)

        def on_connected() -> None:
            self._logger.info("MQTT connecté pour le robot %s", mask(did))

        info = await loop.run_in_executor(None, lambda: cloud.connect(on_message, on_connected))
        if info is None:
            self._logger.warning("Infos du robot %s indisponibles, MQTT non démarré", mask(did))
        await self._read_properties(robot)
        robot.poll_task = asyncio.create_task(self._poll(robot))

    async def _poll(self, robot: Robot) -> None:
        try:
            while True:
                await asyncio.sleep(POLL_INTERVAL_S)
                await self._read_properties(robot)
        except asyncio.CancelledError:
            pass

    async def _read_properties(self, robot: Robot) -> None:
        params = [{"did": robot.did, "siid": s, "piid": p} for (s, p) in PROPERTIES]
        loop = asyncio.get_running_loop()
        try:
            result = await loop.run_in_executor(None, lambda: robot.cloud.send("get_properties", params))
        except Exception as ex:  # noqa: BLE001
            self._logger.warning("Lecture des propriétés de %s impossible : %s", mask(robot.did), ex)
            return
        if not isinstance(result, list):
            self._logger.warning("Lecture des propriétés de %s : pas de réponse", mask(robot.did))
            await self.add_change(f"devices::{robot.did}::online", False)
            return
        await self.add_change(f"devices::{robot.did}::online", True)
        for item in result:
            if isinstance(item, dict) and item.get("code", 0) == 0 and "value" in item:
                await self._publish(robot, item.get("siid"), item.get("piid"), item["value"])

    async def _call_action(self, robot: Robot, siid: int, aiid: int, args: list) -> None:
        params = {"did": robot.did, "siid": siid, "aiid": aiid, "in": args}
        result = await self._send(robot, "action", params)
        self._logger.info("Action %s.%s sur %s : %s", siid, aiid, mask(robot.did), self._result_text(result))

    async def _set_property(self, robot: Robot, siid: int, piid: int, value) -> None:
        params = [{"did": robot.did, "siid": siid, "piid": piid, "value": value}]
        result = await self._send(robot, "set_properties", params)
        self._logger.info("Réglage %s.%s = %s sur %s : %s", siid, piid, value, mask(robot.did), self._result_text(result))

    async def _send(self, robot: Robot, method: str, params):
        loop = asyncio.get_running_loop()
        try:
            return await loop.run_in_executor(None, lambda: robot.cloud.send(method, params))
        except Exception as ex:  # noqa: BLE001
            self._logger.warning("Envoi %s impossible : %s", method, ex)
            return None

    @staticmethod
    def _result_text(result) -> str:
        # Pas de réponse ne veut pas dire échec : le cloud renvoie parfois 80001
        # (robot injoignable) alors que l'ordre est exécuté. L'état réel arrive par MQTT.
        if result is None:
            return "pas d'accusé de réception, l'état sera confirmé par MQTT"
        if isinstance(result, list):
            result = result[0] if result else {}
        code = result.get("code") if isinstance(result, dict) else None
        return "OK" if code == 0 else f"code {code}"

    async def _on_mqtt(self, robot: Robot, data) -> None:
        if not isinstance(data, dict) or data.get("method") != "properties_changed":
            return
        for item in data.get("params") or []:
            if isinstance(item, dict) and "value" in item:
                await self._publish(robot, item.get("siid"), item.get("piid"), item["value"])

    async def _publish(self, robot: Robot, siid, piid, value) -> None:
        mapping = PROPERTIES.get((siid, piid))
        if mapping is None:
            return
        key, enum = mapping
        base = f"devices::{robot.did}::{key}"
        await self.add_change(base, value)
        if enum is not None:
            await self.add_change(f"{base}_name", enum_name(enum, value))

    # ------------------------------------------------------------------ arrêt

    async def _disconnect(self) -> None:
        loop = asyncio.get_running_loop()
        clouds = {id(r.cloud): r.cloud for r in self._robots.values()}
        if self._cloud is not None:
            clouds[id(self._cloud)] = self._cloud
        for robot in self._robots.values():
            if robot.poll_task is not None:
                robot.poll_task.cancel()
        self._robots = {}
        self._cloud = None
        self._credentials = None
        self._login_fingerprint = None
        for cloud in clouds.values():
            try:
                await loop.run_in_executor(None, cloud.disconnect)
            except Exception as ex:  # noqa: BLE001
                self._logger.debug("Déconnexion : %s", ex)


if __name__ == "__main__":
    MyDreameDaemon().run()
