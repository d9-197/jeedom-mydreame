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
import base64
import hashlib
import json
import os
import re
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
# Statuts « nettoyage de pièces » et « nettoyage de zone » (DreameVacuumStatus, types.py)
SEGMENT_CLEANING_STATUS = 18
ZONE_CLEANING_STATUS = 19
# États où le robot se déplace (DreameVacuumState) : carte relue pendant ce temps.
MOVING_STATES = {1, 5, 7, 10, 12, 15, 17, 18, 25, 27}
# Délai entre deux cartes complètes pendant un déplacement.
LIVE_MAP_S = 45
# Côté du carré nettoyé pour « aller à un point » (2 cases de 50 mm, comme Tasshack go_to).
GO_TO_SIZE = 100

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
    (16, 1): ("sensor_dirty_left", None),
    (4, 27): ("child_lock", None),
    (7, 1): ("volume", None),
    (5, 1): ("dnd", None),
    (5, 2): ("dnd_start", None),
    (5, 3): ("dnd_end", None),
    (5, 4): ("dnd_task", None),
    (6, 7): ("multi_floor_map", None),
    (6, 8): ("map_list", None),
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


class Account:
    """Un compte Dreamehome : identifiants, session du compte et appareils."""

    def __init__(self, index: int, email: str, password: str, region: str) -> None:
        self.index = index
        self.email = email
        self.password = password
        self.region = region
        self.cloud: DreameVacuumDreameHomeCloudProtocol | None = None
        self.status = "not_connected"
        self.devices: list[dict] = []


class Robot:
    """Un robot suivi : sa session cloud (HTTP + MQTT) et sa tâche de relecture."""

    def __init__(self, did: str, model: str, cloud: DreameVacuumDreameHomeCloudProtocol,
                 account: Account | None = None) -> None:
        self.account = account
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
        self.live_task: asyncio.Task | None = None
        self.current_map_id: int | None = None  # carte en cours (id de la carte enregistrée)
        self.virtual: dict = {}  # zones et murs virtuels de la carte (champ « vw »)
        self.dnd_tasks: list | None = None  # plages « ne pas déranger » (5.4) si le robot les utilise
        self.map_list_object: str | None = None
        self.seg_inf: dict = {}
        self.saved_map_status = -1


class MyDreameDaemon(BaseDaemon):
    def __init__(self) -> None:
        super().__init__(on_start_cb=self.on_start, on_message_cb=self.on_message, on_stop_cb=self.on_stop)
        self._accounts: list[Account] = []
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
            accounts = message.get("accounts")
            if not isinstance(accounts, list):  # ancien format : un seul compte
                accounts = [{k: message.get(k, "") for k in ("email", "password", "region")}]
            await self._login(accounts)
        elif action == "list_devices":
            await self._send_devices()
        elif action in ("clean_zones", "go_to", "select_map", "map_edit", "dnd"):
            robot = self._robots.get(str(message.get("did", "")))
            if robot is None:
                self._logger.warning("Commande pour un robot non suivi : %s", mask(message.get("did")))
            elif action == "clean_zones":
                await self._clean_zones(robot, message.get("zones") or [], int(message.get("repeat") or 1))
            elif action == "go_to":
                await self._go_to(robot, message.get("x"), message.get("y"))
            elif action == "select_map":
                await self._update_map_data(robot, {"sm": {}, "mapid": int(message.get("map_id"))})
            elif action == "map_edit":
                await self._map_edit(robot, message)
            else:
                await self._set_dnd(robot, message.get("enabled"), message.get("start"), message.get("end"))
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

    async def _login(self, accounts: list[dict]) -> None:
        """Connexion à chaque compte (3 au plus), puis suivi de leurs robots."""
        wanted = [
            Account(i, str(a.get("email") or ""), str(a.get("password") or ""), str(a.get("region") or "eu"))
            for i, a in enumerate(accounts)
        ]
        wanted = [a for a in wanted if a.email and a.password]
        if not wanted:
            await self.send_to_jeedom({"account": {"status": "missing_credentials", "statuses": {}}})
            return

        fingerprint = hashlib.sha256(
            "\n".join(f"{a.index}\n{a.email}\n{a.password}\n{a.region}" for a in wanted).encode()
        ).hexdigest()
        loop = asyncio.get_running_loop()
        async with self._login_lock:
            if (
                self._accounts
                and fingerprint == self._login_fingerprint
                and loop.time() - self._login_time < LOGIN_DEBOUNCE_S
            ):
                self._logger.debug("Connexion déjà faite il y a moins de %ss, demande ignorée", LOGIN_DEBOUNCE_S)
                return

            await self._disconnect()
            for account in wanted:
                self._logger.info("Connexion au compte %d %s (région %s)", account.index + 1,
                                  mask(account.email), account.region)
                cloud = DreameVacuumDreameHomeCloudProtocol(account.email, account.password, "dreame", account.region)
                # La couche Tasshack est synchrone (threads) : on l'exécute hors de la boucle asyncio.
                try:
                    logged = await loop.run_in_executor(None, cloud.login)
                except Exception as ex:  # noqa: BLE001
                    self._logger.error("Erreur pendant la connexion : %s", ex)
                    logged = False
                if logged:
                    account.cloud = cloud
                    account.status = "connected"
                else:
                    account.status = "auth_failed" if cloud.auth_failed else "error"
                    self._logger.warning("Connexion au compte %d refusée (%s)", account.index + 1, account.status)
            self._accounts = wanted
            self._login_fingerprint = fingerprint
            self._login_time = loop.time()

            await self._send_devices()
            for account in self._accounts:
                for device in account.devices:
                    if ".vacuum." in str(device.get("model", "")):
                        await self._watch(account, device["did"], device["model"])

    async def _send_devices(self) -> list[dict]:
        """Relit les appareils de chaque compte connecté et envoie l'état des comptes à Jeedom."""
        loop = asyncio.get_running_loop()
        devices: list[dict] = []
        for account in self._accounts:
            if account.cloud is None:
                continue
            account.devices = await loop.run_in_executor(None, self._list_devices, account)
            self._logger.info("Compte %d : %d appareil(s)", account.index + 1, len(account.devices))
            devices.extend(account.devices)
        statuses = {str(a.index): a.status for a in self._accounts}
        # « status » garde le sens d'avant : connecté si au moins un compte l'est.
        if not self._accounts:
            status = "not_connected"
        elif any(a.status == "connected" for a in self._accounts):
            status = "connected"
        else:
            status = self._accounts[0].status
        await self.send_to_jeedom({"account": {"status": status, "statuses": statuses, "devices": devices}})
        for device in devices:
            await self.add_change(f"devices::{device['did']}::online", bool(device.get("online")))
        return devices

    def _list_devices(self, account: Account) -> list[dict]:
        data = account.cloud.get_devices() if account.cloud else None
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
                    "account": account.index,
                }
            )
            self._logger.debug("Appareil %s : %s", mask(d.get("did")), d.get("model"))
        return devices

    # ------------------------------------------------------------------ robots

    async def _watch(self, account: Account, did: str, model: str) -> None:
        """Ouvre la session MQTT d'un robot, lit ses propriétés et lance la relecture périodique."""
        if did in self._robots or account.cloud is None:
            return
        loop = asyncio.get_running_loop()

        # Le premier robot réutilise la session du compte. Les suivants ouvrent leur
        # propre session (Tasshack gère un robot par session MQTT) avec le mot de passe,
        # pour ne pas partager un même refresh token entre deux sessions.
        if not any(r.cloud is account.cloud for r in self._robots.values()):
            cloud = account.cloud
        else:
            cloud = DreameVacuumDreameHomeCloudProtocol(account.email, account.password, "dreame", account.region)
            if not await loop.run_in_executor(None, cloud.login):
                self._logger.error("Connexion impossible pour le robot %s", mask(did))
                return

        robot = Robot(did, model, cloud, account)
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
        if robot.current_map_id is not None:
            await self.add_change(f"devices::{robot.did}::current_map", robot.current_map_id)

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
        saved = robot.saved_frame.payload if robot.saved_frame is not None else {}
        robot.current_map_id = robot.saved_frame.map_id if robot.saved_frame is not None else current.map_id
        robot.virtual = payload.get("vw") or saved.get("vw") or {}
        robot.seg_inf = saved.get("seg_inf") or payload.get("seg_inf") or {}
        robot.saved_map_status = payload.get("ris", -1)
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
        self._logger.info("Carte de %s enregistrée (%d octets, outils du widget : %s)", mask(robot.did), len(png),
                          "oui" if zones and zones.get("transform") else "non")
        await self.add_change(f"devices::{robot.did}::map_time", int(time.time()))

    # ------------------------------------------------------------------ carte en direct

    def _update_live_map(self, robot: Robot) -> None:
        """Pendant un déplacement, carte complète redemandée toutes les LIVE_MAP_S secondes.

        Le robot envoie surtout des trames partielles (P) qu'on ne sait pas fusionner :
        on redemande donc une trame complète, comme au démarrage.
        """
        try:
            moving = int(robot.props.get("state", 0)) in MOVING_STATES
        except (TypeError, ValueError):
            moving = False
        running = robot.live_task is not None and not robot.live_task.done()
        if moving and not running:
            robot.live_task = asyncio.create_task(self._live_loop(robot))
        elif not moving and running:
            robot.live_task.cancel()
            robot.live_task = None
            asyncio.create_task(self._fetch_map_later(robot, 10))  # carte de fin de trajet

    async def _live_loop(self, robot: Robot) -> None:
        try:
            while True:
                await asyncio.sleep(LIVE_MAP_S)
                if time.monotonic() - robot.map_time >= LIVE_MAP_S - 5:
                    await self._fetch_map(robot)
        except asyncio.CancelledError:
            pass

    async def _fetch_map_later(self, robot: Robot, delay: float) -> None:
        await asyncio.sleep(delay)
        if self._robots.get(robot.did) is robot:
            await self._fetch_map(robot)

    # ------------------------------------------------------------------ zones et points

    async def _clean_zones(self, robot: Robot, zones: list, repeat: int) -> None:
        """Nettoyage de rectangles [x0, y0, x1, y1] en mm (coordonnées du robot), cf. clean_zone de Tasshack."""
        suction = int(robot.props.get("suction_level", 1))
        water = int(robot.props.get("water_volume", 2))
        areas = []
        for zone in zones:
            try:
                x0, x1 = sorted((float(zone[0]), float(zone[2])))
                y0, y1 = sorted((float(zone[1]), float(zone[3])))
            except (TypeError, ValueError, IndexError):
                self._logger.warning("Zone invalide : %s", zone)
                return
            if x1 - x0 <= GO_TO_SIZE or y1 - y0 <= GO_TO_SIZE:
                self._logger.warning("Zone trop petite (10 cm de côté au moins) : %s", zone)
                return
            areas.append([round(x0), round(y0), round(x1), round(y1), max(1, repeat), suction, water])
        if not areas:
            self._logger.warning("Nettoyage de zone demandé sans zone")
            return
        await self._start_custom(robot, ZONE_CLEANING_STATUS, {"areas": areas})

    async def _go_to(self, robot: Robot, x, y) -> None:
        """Envoie le robot sur un point : petit nettoyage de zone autour, comme go_to de Tasshack
        pour les robots sans fonction « croisière » ; aspiration silencieuse, un passage."""
        try:
            x, y = float(x), float(y)
        except (TypeError, ValueError):
            self._logger.warning("Point invalide : %s, %s", x, y)
            return
        half = GO_TO_SIZE // 2
        area = [round(x - half), round(y - half), round(x + half), round(y + half), 1, 0, 1]
        await self._start_custom(robot, ZONE_CLEANING_STATUS, {"areas": [area]})

    async def _start_custom(self, robot: Robot, status: int, parameters: dict) -> None:
        value = json.dumps(parameters, separators=(",", ":"))
        await self._call_action(robot, 4, 1, [{"piid": 1, "value": status}, {"piid": 10, "value": value}])

    # ------------------------------------------------------------------ cartes (étages)

    async def _map_list_changed(self, robot: Robot, value) -> None:
        try:
            info = json.loads(value) if isinstance(value, str) else value
        except ValueError:
            return
        if not isinstance(info, dict):
            return
        name = info.get("object_name") or info.get("obj_name")
        if name and name != robot.map_list_object:
            robot.map_list_object = name
            asyncio.create_task(self._fetch_map_list(robot))

    async def _fetch_map_list(self, robot: Robot) -> None:
        try:
            maps = await asyncio.get_running_loop().run_in_executor(None, self._read_map_list, robot)
        except Exception as ex:  # noqa: BLE001
            self._logger.warning("Liste des cartes de %s illisible : %s", mask(robot.did), ex)
            return
        self._logger.info("%d carte(s) enregistrée(s) pour %s", len(maps), mask(robot.did))
        await self.add_change(f"devices::{robot.did}::maps", maps)

    def _read_map_list(self, robot: Robot) -> list[dict]:
        """Cartes enregistrées (fichier désigné par 6.8, champ mapstr), cf. request_map_list de Tasshack."""
        url = robot.cloud.get_interim_file_url(robot.map_list_object)
        content = robot.cloud.get_file(url) if url else None
        if not content:
            raise MapDecodeError("fichier de la liste des cartes non téléchargé")
        info = json.loads(content.decode())
        maps = []
        for index, entry in enumerate(info.get("mapstr") or []):
            raw = entry.get("map")
            if not raw and info.get("server") == 1 and entry.get("rismobj"):
                file_url = robot.cloud.get_interim_file_url(entry["rismobj"])
                data = robot.cloud.get_file(file_url) if file_url else None
                raw = data.decode() if data else None
            if not raw:
                continue
            try:
                frame = Frame(*decode_frame(raw, model_iv(robot.model)))
            except MapDecodeError as ex:
                self._logger.debug("Carte %d illisible : %s", index, ex)
                continue
            maps.append({"id": frame.map_id, "name": entry.get("name") or f"Carte {index + 1}"})
        return maps

    # ------------------------------------------------------------------ édition de carte

    async def _update_map_data(self, robot: Robot, data: dict) -> bool:
        """Action UPDATE_MAP_DATA (6.2, paramètre 6.4) de Tasshack, puis relecture de la carte."""
        value = json.dumps(data, separators=(",", ":"))
        self._logger.info("Modification de carte sur %s : %s", mask(robot.did), value)
        result = await self._send(
            robot, "action", {"did": robot.did, "siid": 6, "aiid": 2, "in": [{"piid": 4, "value": value}]}
        )
        self._logger.info("Modification de carte : %s", self._result_text(result))
        asyncio.create_task(self._fetch_map_later(robot, 5))
        robot.map_list_object = None  # la liste des cartes sera relue à son prochain changement
        return isinstance(result, dict) and result.get("code") == 0

    async def _map_edit(self, robot: Robot, message: dict) -> None:
        op = message.get("op")
        map_id = robot.current_map_id
        if map_id is None:
            self._logger.warning("Carte inconnue : relisez la carte avant de la modifier")
            return
        if robot.props.get("state") is not None and int(robot.props["state"]) in MOVING_STATES:
            self._logger.warning("Modification de carte refusée pendant un déplacement du robot")
            return
        try:
            if op == "rename":
                seg = int(message["room"])
                name = str(message.get("name") or "").strip()
                if not name:
                    self._logger.warning("Nom de pièce vide")
                    return
                info = {"name": base64.b64encode(name.encode()).decode(), "type": 0, "index": 0}
                room_id = (robot.seg_inf.get(str(seg)) or {}).get("roomID")
                if room_id is not None:
                    info["roomID"] = room_id
                await self._update_map_data(robot, {"nsr": {str(seg): info}, "mapid": map_id})
            elif op == "merge":
                rooms = [int(r) for r in message.get("rooms") or []]
                if len(rooms) != 2:
                    self._logger.warning("Fusion : deux pièces attendues, reçu %s", rooms)
                    return
                await self._update_map_data(robot, {"msr": rooms, "mapid": map_id})
            elif op == "split":
                seg = int(message["room"])
                line = [round(float(v)) for v in message.get("line") or []]
                if len(line) != 4:
                    self._logger.warning("Découpe : ligne [x0, y0, x1, y1] attendue")
                    return
                await self._update_map_data(robot, {"dsrid": line + [seg], "mapid": map_id})
            elif op in ("add_no_go", "add_no_mop", "add_wall", "clear_virtual"):
                virtual = {k: list(robot.virtual.get(k) or []) for k in ("line", "rect", "mop")}
                if op == "clear_virtual":
                    virtual = {"line": [], "rect": [], "mop": []}
                else:
                    coords = [round(float(v)) for v in message.get("coords") or []]
                    if len(coords) != 4:
                        self._logger.warning("Coordonnées [x0, y0, x1, y1] attendues")
                        return
                    if op == "add_wall":
                        virtual["line"].append(coords)
                    else:
                        x0, x1 = sorted((coords[0], coords[2]))
                        y0, y1 = sorted((coords[1], coords[3]))
                        virtual["rect" if op == "add_no_go" else "mop"].append([x0, y0, x1, y1])
                payload = dict(virtual)
                if robot.saved_map_status != 2:  # même règle que set_restricted_zone
                    payload["temp"] = {}
                if await self._update_map_data(robot, {"vw": payload}):
                    robot.virtual = virtual  # pour une modification suivante avant la relecture
            else:
                self._logger.warning("Modification de carte inconnue : %s", op)
        except (KeyError, TypeError, ValueError) as ex:
            self._logger.warning("Modification de carte invalide (%s) : %s", op, ex)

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
        if key == "dnd_task":
            await self._publish_dnd_task(robot, value)
            return
        if key == "map_list":
            await self._map_list_changed(robot, value)
            return
        if isinstance(value, bool):
            value = int(value)
        base = f"devices::{robot.did}::{key}"
        await self.add_change(base, value)
        if enum is not None:
            await self.add_change(f"{base}_name", enum_name(enum, value))
        if key == "state":
            self._update_live_map(robot)

    # ------------------------------------------------------------------ réglages

    async def _publish_dnd_task(self, robot: Robot, value) -> None:
        """Robots à plages « ne pas déranger » (5.4) : la première plage tient lieu de 5.1 à 5.3."""
        try:
            tasks = json.loads(value) if isinstance(value, str) else value
        except ValueError:
            return
        if not isinstance(tasks, list):
            return
        robot.dnd_tasks = tasks
        if tasks and isinstance(tasks[0], dict):
            first = tasks[0]
            await self.add_change(f"devices::{robot.did}::dnd", int(bool(first.get("en"))))
            await self.add_change(f"devices::{robot.did}::dnd_start", str(first.get("st", "")))
            await self.add_change(f"devices::{robot.did}::dnd_end", str(first.get("et", "")))

    async def _set_dnd(self, robot: Robot, enabled, start, end) -> None:
        """Même logique que set_dnd / set_dnd_start / set_dnd_end / set_dnd_tasks de Tasshack."""
        pattern = re.compile(r"([0-1][0-9]|2[0-3]):[0-5][0-9]$")
        for value in (start, end):
            if value is not None and not pattern.match(str(value)):
                self._logger.warning("Heure « ne pas déranger » invalide (HH:MM attendu) : %s", value)
                return
        if robot.dnd_tasks is not None:
            tasks = [dict(t) for t in robot.dnd_tasks if isinstance(t, dict)]
            if not tasks:
                tasks = [{"id": 1, "en": False, "st": "22:00", "et": "08:00", "wk": 127, "ss": 0}]
            if enabled is not None:
                tasks[0]["en"] = bool(enabled)
            if start is not None:
                tasks[0]["st"] = str(start)
            if end is not None:
                tasks[0]["et"] = str(end)
            if tasks[0].get("st") == tasks[0].get("et"):
                self._logger.warning("Début et fin « ne pas déranger » identiques")
                return
            await self._set_property(robot, 5, 4, json.dumps(tasks, separators=(",", ":")))
            await self._publish_dnd_task(robot, tasks)
            return
        if enabled is not None:
            await self._set_property(robot, 5, 1, bool(enabled))
        if start is not None:
            await self._set_property(robot, 5, 2, str(start))
        if end is not None:
            await self._set_property(robot, 5, 3, str(end))
        await self._read_properties(robot)

    # ------------------------------------------------------------------ arrêt

    async def _disconnect(self) -> None:
        loop = asyncio.get_running_loop()
        clouds = {id(r.cloud): r.cloud for r in self._robots.values()}
        for account in self._accounts:
            if account.cloud is not None:
                clouds[id(account.cloud)] = account.cloud
        for robot in self._robots.values():
            if robot.poll_task is not None:
                robot.poll_task.cancel()
        for robot in self._robots.values():
            if robot.live_task is not None:
                robot.live_task.cancel()
        self._robots = {}
        self._accounts = []
        self._login_fingerprint = None
        for cloud in clouds.values():
            try:
                await loop.run_in_executor(None, cloud.disconnect)
            except Exception as ex:  # noqa: BLE001
                self._logger.debug("Déconnexion : %s", ex)


if __name__ == "__main__":
    MyDreameDaemon().run()
