"""Démon du plugin Jeedom mydreame.

Il tient la connexion au cloud Dreamehome (HTTP + MQTT) avec la couche protocole
de Tasshack/dreame-vacuum (voir dreame/README.md) et dialogue avec Jeedom :
  - Jeedom -> démon : messages JSON sur le socket (bibliothèque jeedomdaemon),
  - démon -> Jeedom : POST JSON sur core/php/jeeMydreame.php.

Messages envoyés à Jeedom :
  {"account": {"status": ..., "devices": [...]}}
  {"devices": {"<did>": {"battery": 100, "state": 13, "state_name": "CHARGING_COMPLETED", ...}}}

L'image de la carte est écrite dans le dossier donné par Jeedom à la connexion
(map_dir, dossier temporaire du plugin) sous le nom map_<did>.png ; le démon
envoie alors devices::<did>::map_time.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sys
import time
from enum import IntEnum

from jeedomdaemon.base_daemon import BaseDaemon

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dreame.protocol import DreameVacuumDreameHomeCloudProtocol  # noqa: E402
from map_render import Frame, render_png  # noqa: E402
from rooms import MapDecodeError, decode_frame, model_iv, rooms_from_map_json  # noqa: E402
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
# Délai minimal entre deux relectures automatiques des pièces (sur changement de carte).
ROOMS_REFRESH_S = 3600
# Délai minimal entre deux demandes de carte complète sur événement MQTT 6.3.
MAP_REFRESH_S = 300
# Délai minimal entre deux images tirées des trames 6.1 reçues par MQTT.
MAP_LIVE_S = 30
# Noms des types de pièce, comme room_type de core/config/labels.php.
ROOM_TYPES = {
    0: "Pièce", 1: "Salon", 2: "Chambre principale", 3: "Bureau", 4: "Cuisine",
    5: "Salle à manger", 6: "Salle de bain", 7: "Balcon", 8: "Couloir", 9: "Buanderie",
    10: "Dressing", 11: "Salle de réunion", 12: "Bureau", 13: "Salle de sport",
    14: "Salle de jeux", 15: "Chambre",
}
# Statut « nettoyage de pièces » et propriété « paramètres de nettoyage » (types.py)
SEGMENT_CLEANING_STATUS = 18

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
    (9, 1): ("main_brush_time_left", None),
    (9, 2): ("main_brush_left", None),
    (10, 1): ("side_brush_time_left", None),
    (10, 2): ("side_brush_left", None),
    (11, 1): ("filter_left", None),
    (11, 2): ("filter_time_left", None),
}


def mask(value, keep: int = 4) -> str:
    s = str(value)
    return s[:keep] + "*" * max(0, len(s) - keep)


def room_label(room: dict) -> str:
    """Même règle que mydreame::roomName (PHP)."""
    if room.get("name"):
        return str(room["name"]).strip()
    kind = int(room.get("type") or 0)
    if kind == 0 or kind not in ROOM_TYPES:
        return f"Pièce {room.get('id')}"
    index = int(room.get("index") or 0)
    return f"{ROOM_TYPES[kind]} {index + 1}" if index > 0 else ROOM_TYPES[kind]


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
        self.props: dict[str, object] = {}
        self.rooms: list[dict] | None = None
        self.rooms_time = 0.0
        self.customized_cleaning = False
        self.saved_frame: Frame | None = None  # carte enregistrée (rism), qui porte les pièces
        self.map_time = 0.0
        self.live_map_time = 0.0


class MyDreameDaemon(BaseDaemon):
    def __init__(self) -> None:
        super().__init__(on_start_cb=self.on_start, on_message_cb=self.on_message, on_stop_cb=self.on_stop)
        self._cloud: DreameVacuumDreameHomeCloudProtocol | None = None
        self._credentials: tuple[str, str, str] | None = None
        self._login_fingerprint: str | None = None
        self._login_time = 0.0
        self._login_lock = asyncio.Lock()
        self._robots: dict[str, Robot] = {}
        self._map_dir: str | None = None

    async def on_start(self):
        self._logger.info("Démon mydreame démarré, en attente du compte Dreamehome")

    async def on_message(self, message: dict):
        action = message.get("action")
        if action == "login":
            if message.get("map_dir"):
                self._map_dir = str(message["map_dir"])
            await self._login(message.get("email", ""), message.get("password", ""), message.get("region", "eu"))
        elif action == "list_devices":
            await self._send_devices()
        elif action in ("get_rooms", "get_map", "clean_rooms"):
            robot = self._robots.get(str(message.get("did", "")))
            if robot is None:
                self._logger.warning("Commande pour un robot non suivi : %s", mask(message.get("did")))
            elif action in ("get_rooms", "get_map"):
                await self._fetch_map(robot)
            else:
                await self._clean_rooms(robot, message.get("rooms") or [], int(message.get("repeat") or 1))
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
        custom = await self._send(robot, "get_properties", [{"did": did, "siid": 4, "piid": 26}])
        robot.customized_cleaning = isinstance(custom, list) and bool(custom) and custom[0].get("code") == 0
        robot.poll_task = asyncio.create_task(self._poll(robot))
        await self._fetch_map(robot)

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
                key = (item.get("siid"), item.get("piid"))
                await self._publish(robot, key[0], key[1], item["value"])
                # 6.3 = nouvelle carte enregistrée sur le cloud : on la relit de temps en temps
                if key == (6, 3) and (
                    robot.rooms is None
                    or time.monotonic() - robot.rooms_time > ROOMS_REFRESH_S
                    or time.monotonic() - robot.map_time > MAP_REFRESH_S
                ):
                    await self._fetch_map(robot)
                # 6.1 = trame de carte poussée par le robot : image directe si trame complète
                elif key == (6, 1) and time.monotonic() - robot.live_map_time > MAP_LIVE_S:
                    await self._live_map(robot, str(item["value"]))

    # ------------------------------------------------------------------ pièces

    async def _fetch_map(self, robot: Robot) -> None:
        """Demande une carte complète : liste des pièces et image."""
        robot.rooms_time = robot.map_time = time.monotonic()
        try:
            rooms, rendered = await asyncio.get_running_loop().run_in_executor(None, self._read_map, robot)
        except MapDecodeError as ex:
            self._logger.warning("Carte de %s illisible : %s", mask(robot.did), ex)
            return
        except Exception as ex:  # noqa: BLE001
            self._logger.warning("Lecture de la carte de %s impossible : %s", mask(robot.did), ex)
            return
        if rooms is None:
            self._logger.info("Aucune liste de pièces dans la carte de %s", mask(robot.did))
        else:
            robot.rooms = rooms
            self._logger.info("%d pièce(s) pour %s", len(rooms), mask(robot.did))
            await self.add_change(f"devices::{robot.did}::rooms", rooms)
        await self._store_map(robot, rendered)

    def _read_map(self, robot: Robot) -> tuple[list[dict] | None, tuple[bytes, dict] | None]:
        """Demande une carte complète au robot, en extrait les pièces et l'image (appel bloquant)."""
        request = json.dumps({"req_type": 1, "frame_type": "I", "force_type": 1}, separators=(",", ":"))
        result = robot.cloud.send(
            "action", {"did": robot.did, "siid": 6, "aiid": 1, "in": [{"piid": 2, "value": request}]}
        )
        if not isinstance(result, dict) or result.get("code") != 0:
            raise MapDecodeError(f"demande de carte refusée : {result}")
        raw = None
        for prop in result.get("out") or []:
            value = prop.get("value")
            if not value:
                continue
            if prop.get("piid") == 1:
                raw = str(value)
            elif prop.get("piid") == 3 and raw is None:
                object_name = str(value)
                name, _, key = object_name.partition(",")
                url = robot.cloud.get_interim_file_url(name)
                content = robot.cloud.get_file(url) if url else None
                if not content:
                    raise MapDecodeError("fichier de carte non téléchargé")
                raw = content.decode(errors="replace") + (f",{key}" if key else "")
        if raw is None:
            raise MapDecodeError("le robot n'a renvoyé aucune carte")
        binary, payload = decode_frame(raw, model_iv(robot.model))
        rooms = rooms_from_map_json(payload)
        if rooms is None:
            self._logger.info("Champs de la carte sans pièces : %s", sorted(payload.keys()))
        else:
            robot.rooms = rooms  # pour les noms affichés sur l'image
        current = Frame(binary, payload)
        if isinstance(payload.get("rism"), str):
            try:
                robot.saved_frame = Frame(*decode_frame(payload["rism"]))
            except MapDecodeError as ex:
                self._logger.warning("Carte enregistrée de %s illisible : %s", mask(robot.did), ex)
        return rooms, self._render(robot, current)

    def _render(self, robot: Robot, current: Frame) -> tuple[bytes, dict] | None:
        try:
            png, zones = render_png(current, robot.saved_frame, robot.rooms, room_label)
        except Exception as ex:  # noqa: BLE001
            self._logger.warning("Image de la carte de %s impossible : %s", mask(robot.did), ex)
            return None
        return (png, zones) if png is not None else None

    async def _live_map(self, robot: Robot, raw: str) -> None:
        robot.live_map_time = time.monotonic()
        loop = asyncio.get_running_loop()

        def build() -> tuple[bytes, dict] | None:
            binary, payload = decode_frame(raw, model_iv(robot.model))
            frame = Frame(binary, payload)
            # Les trames P ne contiennent que les changements : on ne sait pas les fusionner.
            if not frame.is_full:
                return None
            if isinstance(payload.get("rism"), str):
                robot.saved_frame = Frame(*decode_frame(payload["rism"]))
            return self._render(robot, frame)

        try:
            rendered = await loop.run_in_executor(None, build)
        except Exception as ex:  # noqa: BLE001
            self._logger.debug("Trame de carte MQTT ignorée : %s", ex)
            return
        if rendered is not None:
            await self._store_map(robot, rendered)

    async def _store_map(self, robot: Robot, rendered: tuple[bytes, dict] | None) -> None:
        """Écrit map_<did>.png et map_<did>.json (zones des pièces pour le widget)."""
        if rendered is None:
            return
        png, zones = rendered
        if not self._map_dir:
            self._logger.warning("Dossier des cartes inconnu : image non enregistrée")
            return
        base = os.path.join(self._map_dir, f"map_{robot.did}")
        try:
            os.makedirs(self._map_dir, exist_ok=True)
            for path, data in ((base + ".json", json.dumps(zones).encode()), (base + ".png", png)):
                tmp = path + ".tmp"
                with open(tmp, "wb") as handle:
                    handle.write(data)
                os.replace(tmp, path)
        except OSError as ex:
            self._logger.warning("Écriture de la carte impossible : %s", ex)
            return
        self._logger.debug("Carte de %s enregistrée (%d octets)", mask(robot.did), len(png))
        await self.add_change(f"devices::{robot.did}::map_time", int(time.time()))

    async def _clean_rooms(self, robot: Robot, room_ids: list, repeat: int) -> None:
        ids = [int(r) for r in room_ids]
        if not ids:
            self._logger.warning("Nettoyage de pièces demandé sans pièce")
            return
        suction = int(robot.props.get("suction_level", 1))
        water = int(robot.props.get("water_volume", 2))
        # Dernier champ : 1 si le robot gère le nettoyage personnalisé (propriété 4.26),
        # sinon l'ordre de passage (même règle que Tasshack, device.clean_segment).
        selects = [
            [room_id, max(1, repeat), suction, water, 1 if robot.customized_cleaning else index + 1]
            for index, room_id in enumerate(ids)
        ]
        parameters = json.dumps({"selects": selects}, separators=(",", ":"))
        await self._call_action(
            robot, 4, 1, [{"piid": 1, "value": SEGMENT_CLEANING_STATUS}, {"piid": 10, "value": parameters}]
        )

    async def _publish(self, robot: Robot, siid, piid, value) -> None:
        mapping = PROPERTIES.get((siid, piid))
        if mapping is None:
            return
        key, enum = mapping
        robot.props[key] = value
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
