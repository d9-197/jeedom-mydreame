#!/usr/bin/env python3
"""Phase 0 du plugin mydreame : test de faisabilité de l'accès au cloud Dreamehome.

Le script vérifie, sur un vrai compte Dreamehome :
  1. la connexion au compte (OAuth),
  2. la liste des robots du compte,
  3. la lecture de propriétés (batterie, état),
  4. l'envoi d'une action (retour à la base, seulement avec --dock),
  5. la réception d'événements en temps réel par MQTT.

Il réutilise la couche protocole de Tasshack/dreame-vacuum (licence MIT),
téléchargée à une version figée dans .cache/ au premier lancement. Rien n'est
copié dans le dépôt.

Le mot de passe est demandé au clavier et n'est ni affiché, ni enregistré.
Le rapport phase0_report.json ne contient ni mot de passe ni jeton.
"""

from __future__ import annotations

import argparse
import getpass
import importlib
import io
import json
import logging
import sys
import tarfile
import threading
import time
import types
import urllib.request
from pathlib import Path

TASSHACK_TAG = "v2.0.5"
TASSHACK_URL = f"https://codeload.github.com/Tasshack/dreame-vacuum/tar.gz/refs/tags/{TASSHACK_TAG}"
TASSHACK_SUBDIR = "custom_components/dreame_vacuum/dreame/"

HERE = Path(__file__).resolve().parent
CACHE_DIR = HERE / ".cache" / f"tasshack-{TASSHACK_TAG}"
REPORT_FILE = HERE / "phase0_report.json"

# Identifiants MIoT des propriétés lues (source : dreame/types.py de Tasshack)
PROPS = {
    "etat": (2, 1),
    "erreur": (2, 2),
    "batterie": (3, 1),
    "en_charge": (3, 2),
    "statut": (4, 1),
}
ACTION_DOCK = (3, 1)  # siid 3 / aiid 1 : retour à la base


def mask(value, keep: int = 4) -> str:
    s = str(value)
    if len(s) <= keep:
        return "*" * len(s)
    return s[:keep] + "*" * (len(s) - keep)


def redact(text: str, did: str) -> str:
    """Masque le did complet dans un texte affiché ou enregistré."""
    return text.replace(did, mask(did)) if did else text


def fetch_tasshack() -> Path:
    """Télécharge le dossier dreame/ de Tasshack à la version figée, une seule fois."""
    target = CACHE_DIR / "dreame"
    if (target / "protocol.py").exists():
        return target
    print(f"Téléchargement de Tasshack/dreame-vacuum {TASSHACK_TAG}…")
    with urllib.request.urlopen(TASSHACK_URL, timeout=60) as resp:
        data = resp.read()
    target.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        for member in tar.getmembers():
            if not member.isfile():
                continue
            # Le chemin dans l'archive commence par "dreame-vacuum-<version>/"
            parts = member.name.split("/", 1)
            if len(parts) != 2 or not parts[1].startswith(TASSHACK_SUBDIR):
                continue
            name = parts[1][len(TASSHACK_SUBDIR):]
            if "/" in name or not name.endswith(".py"):
                continue
            src = tar.extractfile(member)
            if src is not None:
                (target / name).write_bytes(src.read())
    if not (target / "protocol.py").exists():
        raise RuntimeError("protocol.py introuvable dans l'archive Tasshack")
    return target


def load_protocol_class(pkg_dir: Path):
    """Importe dreame.protocol sans exécuter dreame/__init__.py.

    Le __init__ de Tasshack charge aussi la carte (numpy, mini-racer, Pillow),
    inutile ici. On déclare donc un paquet vide qui pointe sur le dossier.
    """
    pkg = types.ModuleType("dreame")
    pkg.__path__ = [str(pkg_dir)]
    sys.modules["dreame"] = pkg
    module = importlib.import_module("dreame.protocol")
    return module.DreameVacuumDreameHomeCloudProtocol


class Report:
    def __init__(self) -> None:
        self.steps: list[dict] = []

    def add(self, step: str, ok: bool | None, detail: str = "") -> None:
        status = {True: "OK", False: "ÉCHEC", None: "non testé"}[ok]
        print(f"[{status:>9}] {step}" + (f" : {detail}" if detail else ""))
        self.steps.append({"etape": step, "resultat": status, "detail": detail})

    def save(self, extra: dict) -> None:
        REPORT_FILE.write_text(
            json.dumps({"etapes": self.steps, **extra}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"\nRapport écrit dans {REPORT_FILE}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Phase 0 : test d'accès au cloud Dreamehome")
    parser.add_argument("--email", required=True, help="e-mail du compte Dreamehome")
    parser.add_argument("--region", default="eu", help="région du compte : eu (défaut), us, cn, ru, sg…")
    parser.add_argument("--did", help="identifiant du robot si le compte en a plusieurs")
    parser.add_argument("--dock", action="store_true", help="envoyer un retour à la base (le robot bouge)")
    parser.add_argument("--mqtt-wait", type=int, default=60, help="secondes d'écoute MQTT (défaut 60)")
    parser.add_argument("--debug", action="store_true", help="logs détaillés de Tasshack")
    args = parser.parse_args()

    if sys.version_info < (3, 10):
        print("Python 3.10 ou plus récent est requis.")
        return 2

    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )

    report = Report()
    extra: dict = {"tasshack": TASSHACK_TAG, "region": args.region, "python": sys.version.split()[0]}

    try:
        Protocol = load_protocol_class(fetch_tasshack())
    except Exception as ex:  # noqa: BLE001
        report.add("Chargement de Tasshack", False, repr(ex))
        report.save(extra)
        return 1

    password = getpass.getpass("Mot de passe Dreamehome (non affiché) : ")
    proto = Protocol(args.email, password, "dreame", args.region)

    # 1. Connexion
    t0 = time.monotonic()
    try:
        logged = proto.login()
    except Exception as ex:  # noqa: BLE001
        logged = False
        extra["login_exception"] = repr(ex)
    report.add("1. Connexion au compte", logged, f"{time.monotonic() - t0:.1f} s")
    if not logged:
        if getattr(proto, "auth_failed", False):
            extra["login_echec"] = "identifiants refusés (vérifier e-mail, mot de passe, région)"
        report.save(extra)
        return 1

    # 2. Liste des robots
    devices = proto.get_devices()
    records = (devices or {}).get("page", {}).get("records", []) if isinstance(devices, dict) else []
    vacuums = [d for d in records if ".vacuum." in str(d.get("model", ""))]
    extra["robots"] = [
        {
            "modele": d.get("model"),
            "nom": d.get("customName") or (d.get("deviceInfo") or {}).get("displayName"),
            "did": mask(d.get("did")),
            "en_ligne": d.get("online"),
        }
        for d in records
    ]
    report.add("2. Liste des robots", bool(vacuums), f"{len(records)} appareil(s), {len(vacuums)} aspirateur(s)")
    for d in extra["robots"]:
        print(f"           - {d['nom']} ({d['modele']}), did {d['did']}, en ligne : {d['en_ligne']}")
    if not vacuums:
        report.save(extra)
        return 1

    robot = vacuums[0]
    if args.did:
        chosen = [d for d in vacuums if str(d.get("did")) == args.did]
        if not chosen:
            report.add("Choix du robot", False, "did introuvable dans le compte")
            report.save(extra)
            return 1
        robot = chosen[0]
    did = str(robot["did"])
    extra["robot_teste"] = robot.get("model")

    # 3. Connexion au robot + démarrage MQTT
    mqtt_messages: list = []
    mqtt_connected = threading.Event()

    def on_message(data) -> None:
        mqtt_messages.append(data)
        print(f"           MQTT : {redact(json.dumps(data, ensure_ascii=False), did)[:300]}")

    def on_connected() -> None:
        mqtt_connected.set()

    proto._did = did  # même usage que Tasshack (device.py)
    info = proto.connect(message_callback=on_message, connected_callback=on_connected)
    report.add("3. Infos du robot", info is not None)

    # 4. Lecture des propriétés
    params = [{"did": did, "siid": s, "piid": p} for (s, p) in PROPS.values()]
    try:
        result = proto.send("get_properties", params)
    except Exception as ex:  # noqa: BLE001
        result = None
        extra["get_properties_exception"] = repr(ex)
    values = {}
    if isinstance(result, list):
        by_key = {(r.get("siid"), r.get("piid")): r for r in result if isinstance(r, dict)}
        for name, key in PROPS.items():
            r = by_key.get(key, {})
            values[name] = r.get("value") if r.get("code", 0) == 0 else f"code {r.get('code')}"
    extra["proprietes"] = values
    report.add("4. Lecture batterie / état", "batterie" in values and isinstance(values["batterie"], int),
               json.dumps(values, ensure_ascii=False))

    # 5. Action
    if args.dock:
        siid, aiid = ACTION_DOCK
        try:
            res = proto.send("action", {"did": did, "siid": siid, "aiid": aiid, "in": []})
        except Exception as ex:  # noqa: BLE001
            res = None
            extra["action_exception"] = repr(ex)
        # Tasshack signale que le cloud peut ne rien renvoyer (code 80001) alors que
        # l'action s'exécute : on regarde aussi si un événement MQTT arrive ensuite.
        report.add("5. Retour à la base", res is not None, redact(json.dumps(res, ensure_ascii=False), did)[:200])
    else:
        report.add("5. Retour à la base", None, "relancer avec --dock pour tester une action")

    # 6. MQTT
    print(f"\nÉcoute MQTT pendant {args.mqtt_wait} s. Pour provoquer un événement, change par exemple"
          " la puissance d'aspiration dans l'app Dreamehome.")
    deadline = time.monotonic() + args.mqtt_wait
    while time.monotonic() < deadline:
        time.sleep(1)
    extra["mqtt_connecte"] = mqtt_connected.is_set()
    extra["mqtt_nb_messages"] = len(mqtt_messages)
    report.add("6. Événements MQTT", len(mqtt_messages) > 0,
               f"connecté : {mqtt_connected.is_set()}, {len(mqtt_messages)} message(s)")

    try:
        proto.disconnect()
    except Exception:  # noqa: BLE001
        pass
    report.save(extra)
    return 0


if __name__ == "__main__":
    sys.exit(main())
