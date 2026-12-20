#!/usr/bin/env python3
"""Phase 5 : sonde « pièces » du plugin mydreame.

Avant d'écrire le nettoyage par pièce, ce script regarde ce que le robot renvoie
quand on lui demande sa carte, et si l'on peut en tirer la liste des pièces
(identifiant + nom) sans le module carte complet de Tasshack.

Étapes :
  1. connexion au compte et au robot (comme la phase 0),
  2. lecture de la propriété 4.26 (nettoyage personnalisé), qui fixe le format
     de la commande de nettoyage par pièce,
  3. demande d'une carte complète (action 6.1, trame « I »),
  4. décodage des données reçues (directement, par fichier cloud, ou par MQTT),
  5. écoute MQTT pendant --mqtt-wait secondes pour décoder d'autres trames.

Le script ne lance aucun nettoyage : le robot ne bouge pas.
Le rapport rooms_report.json contient les noms de pièces trouvés, sans mot de
passe ni jeton.

Lancement : depuis le dossier tools/phase5, avec le même environnement Python
que la phase 0 (pip install -r ../phase0/requirements.txt).
"""

from __future__ import annotations

import argparse
import base64
import getpass
import json
import logging
import struct
import sys
import threading
import time
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "resources" / "mydreamed"))
from dreame.protocol import DreameVacuumDreameHomeCloudProtocol  # noqa: E402
from dreame.types import SEGMENT_TYPE_CODE_TO_NAME  # noqa: E402

REPORT_FILE = HERE / "rooms_report.json"
HEADER_SIZE = 27  # en-tête binaire des trames de carte (DreameVacuumMapDecoder.HEADER_SIZE)


def mask(value, keep: int = 4) -> str:
    s = str(value)
    return s[:keep] + "*" * max(0, len(s) - keep)


def decode_frame(raw: str) -> dict:
    """Décode une trame de carte non chiffrée et renvoie ce qu'on en tire.

    Format (d'après dreame/map.py de Tasshack) : base64 « url-safe », éventuellement
    suivi de ",<clé>" si la trame est chiffrée ; puis zlib ; puis un en-tête de
    27 octets, une image largeur x hauteur et un JSON qui contient « seg_inf ».
    """
    info: dict = {"longueur": len(raw)}
    data = raw.replace("_", "/").replace("-", "+")
    if "," in data:
        data, key = data.split(",", 1)
        info["chiffree"] = True
        info["cle_presente"] = bool(key)
    try:
        binary = base64.decodebytes(data.encode())
    except Exception as ex:  # noqa: BLE001
        info["erreur"] = f"base64 : {ex}"
        return info
    try:
        binary = zlib.decompress(binary)
    except Exception as ex:  # noqa: BLE001
        info["erreur"] = f"zlib : {ex} (trame probablement chiffrée)"
        return info
    if len(binary) < HEADER_SIZE:
        info["erreur"] = "trame trop courte"
        return info
    info["map_id"], info["frame_id"] = struct.unpack_from("<HH", binary, 0)
    info["frame_type"] = chr(binary[4]) if 32 <= binary[4] < 127 else binary[4]
    width, height = struct.unpack_from("<HH", binary, 19)
    image_end = HEADER_SIZE + width * height
    info["taille_image"] = f"{width}x{height}"
    if len(binary) <= image_end:
        return info
    try:
        payload = json.loads(binary[image_end:].decode("utf-8"))
    except Exception as ex:  # noqa: BLE001
        info["erreur"] = f"JSON : {ex}"
        return info
    info["cles_json"] = sorted(payload.keys())
    seg_inf = payload.get("seg_inf")
    if isinstance(seg_inf, dict):
        rooms = []
        for seg_id, seg in seg_inf.items():
            name = None
            if seg.get("name"):
                try:
                    name = base64.b64decode(seg["name"]).decode("utf-8")
                except Exception:  # noqa: BLE001
                    name = seg["name"]
            room_type = int(seg.get("type") or 0)
            rooms.append(
                {
                    "id": int(seg_id),
                    "nom": name,
                    "type": room_type,
                    "nom_par_defaut": SEGMENT_TYPE_CODE_TO_NAME.get(room_type, "Room"),
                    "index": seg.get("index"),
                }
            )
        info["pieces"] = sorted(rooms, key=lambda r: r["id"])
    return info


def main() -> int:
    parser = argparse.ArgumentParser(description="Phase 5 : liste des pièces du robot Dreame")
    parser.add_argument("--email", required=True)
    parser.add_argument("--region", default="eu")
    parser.add_argument("--did", help="identifiant du robot si le compte en a plusieurs")
    parser.add_argument("--mqtt-wait", type=int, default=30)
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(level=logging.DEBUG if args.debug else logging.WARNING,
                        format="%(levelname)s %(name)s: %(message)s")
    report: dict = {"etapes": []}

    def step(name: str, detail) -> None:
        print(f"- {name} : {json.dumps(detail, ensure_ascii=False)[:600]}")
        report["etapes"].append({"etape": name, "detail": detail})

    password = getpass.getpass("Mot de passe Dreamehome (non affiché) : ")
    cloud = DreameVacuumDreameHomeCloudProtocol(args.email, password, "dreame", args.region)
    if not cloud.login():
        step("connexion", "échec")
        REPORT_FILE.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return 1

    records = ((cloud.get_devices() or {}).get("page") or {}).get("records") or []
    robots = [d for d in records if ".vacuum." in str(d.get("model", ""))]
    if args.did:
        robots = [d for d in robots if str(d.get("did")) == args.did]
    if not robots:
        step("robot", "aucun aspirateur trouvé")
        REPORT_FILE.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return 1
    did = str(robots[0]["did"])
    report["modele"] = robots[0].get("model")
    step("robot", {"modele": robots[0].get("model"), "did": mask(did)})

    frames: list[str] = []
    lock = threading.Lock()

    def on_message(data) -> None:
        if isinstance(data, dict) and data.get("method") == "properties_changed":
            for p in data.get("params") or []:
                if p.get("siid") == 6 and p.get("piid") == 1 and isinstance(p.get("value"), str):
                    with lock:
                        frames.append(p["value"])
                elif p.get("siid") == 6 and p.get("piid") == 3:
                    print(f"  MQTT 6.3 (nom d'objet carte) reçu, longueur {len(str(p.get('value')))}")

    cloud._did = did
    cloud.connect(on_message, lambda: None)

    # 2. Nettoyage personnalisé (4.26) : présent => index 1 pour chaque pièce dans « selects »
    props = cloud.send("get_properties", [{"did": did, "siid": 4, "piid": 26}])
    step("propriete 4.26 (nettoyage personnalisé)", props)

    # 3. Demande d'une carte complète
    request = json.dumps({"req_type": 1, "frame_type": "I", "force_type": 1}, separators=(",", ":"))
    result = cloud.send("action", {"did": did, "siid": 6, "aiid": 1, "in": [{"piid": 2, "value": request}]})
    out = (result or {}).get("out") if isinstance(result, dict) else None
    step("demande de carte (code)", (result or {}).get("code") if isinstance(result, dict) else result)

    decoded: list[dict] = []
    for prop in out or []:
        piid, value = prop.get("piid"), prop.get("value")
        if value in (None, ""):
            continue
        if piid == 1:
            step("reponse : carte brute (6.1)", {"longueur": len(value)})
            decoded.append(decode_frame(value))
        elif piid == 3:
            object_name = str(value)
            step("reponse : nom d'objet (6.3)", {"chiffre": "," in object_name, "longueur": len(object_name)})
            name_only = object_name.split(",")[0]
            url = cloud.get_interim_file_url(name_only)
            if url:
                content = cloud.get_file(url)
                if content:
                    step("fichier carte téléchargé", {"octets": len(content)})
                    suffix = object_name[len(name_only):]  # ",<clé>" éventuel
                    decoded.append(decode_frame(content.decode(errors="replace") + suffix))
                else:
                    step("fichier carte", "téléchargement impossible")
            else:
                step("fichier carte", "URL non obtenue")
        elif piid == 13:
            step("reponse : ancienne carte (6.13)", {"debut": str(value)[:2]})
            parts = str(value).split(",")
            if parts[0] == "0" and len(parts) > 1:
                decoded.append(decode_frame(parts[1]))
        else:
            step(f"reponse : piid {piid}", str(value)[:80])

    # 5. Écoute MQTT
    print(f"\nÉcoute MQTT pendant {args.mqtt_wait} s…")
    time.sleep(args.mqtt_wait)
    with lock:
        received = list(frames)
    step("trames MQTT 6.1 reçues", len(received))
    for raw in received:
        decoded.append(decode_frame(raw))

    report["trames_decodees"] = decoded
    rooms = {}
    for frame in decoded:
        for room in frame.get("pieces", []):
            rooms[room["id"]] = room
    report["pieces"] = sorted(rooms.values(), key=lambda r: r["id"])
    print("\nPièces trouvées :")
    for room in report["pieces"]:
        print(f"  {room['id']:>3}  {room['nom'] or '(sans nom)'}  [type {room['type']} = {room['nom_par_defaut']}]")
    if not rooms:
        print("  aucune (voir rooms_report.json)")

    try:
        cloud.disconnect()
    except Exception:  # noqa: BLE001
        pass
    REPORT_FILE.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nRapport écrit dans {REPORT_FILE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
