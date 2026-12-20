"""Liste des pièces d'un robot Dreame à partir de ses données de carte.

Reprend le format décrit par dreame/map.py de Tasshack (DreameVacuumMapDecoder),
réduit à ce dont le plugin a besoin : les identifiants et noms des pièces.

Une trame de carte est une chaîne base64 « url-safe ». Si elle est chiffrée, la
clé de la trame suit une virgule (« <données>,<clé> ») et le vecteur
d'initialisation dépend du modèle (table DEVICE_INFO de Tasshack). Une fois
déchiffrée et décompressée (zlib) : en-tête de 27 octets, image largeur x hauteur,
puis un JSON dont « seg_inf » décrit les pièces.
"""

from __future__ import annotations

import base64
import hashlib
import json
import struct
import zlib

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

HEADER_SIZE = 27

_device_info = None


def model_iv(model: str) -> str | None:
    """Vecteur d'initialisation du modèle (dreame.vacuum.r2240 -> clé de DEVICE_INFO), ou None."""
    global _device_info
    if _device_info is None:
        from dreame.const import DEVICE_INFO  # import tardif : gros fichier

        _device_info = json.loads(zlib.decompress(base64.b64decode(DEVICE_INFO), zlib.MAX_WBITS | 32))
    devices, _capabilities, keys, models = _device_info
    short = model[model.rfind(".") + 1:]
    if short not in models:
        return None
    device = devices[models[short]]
    if len(device) == 4 and 0 <= device[3] < len(keys):
        return keys[device[3]]
    return None


class MapDecodeError(Exception):
    pass


def decode_frame(raw: str, iv: str | None = None) -> tuple[bytes, dict]:
    """Décode une trame de carte : (données binaires décompressées, JSON). Lève MapDecodeError."""
    data = raw.strip().replace("_", "/").replace("-", "+")
    key = None
    if "," in data:
        data, key = data.split(",", 1)
    try:
        binary = base64.decodebytes(data.encode())
    except Exception as ex:  # noqa: BLE001
        raise MapDecodeError(f"base64 : {ex}") from ex
    if key:
        if not iv:
            raise MapDecodeError("trame chiffrée et clé du modèle inconnue")
        cipher = Cipher(
            algorithms.AES(hashlib.sha256(key.encode()).hexdigest()[0:32].encode()),
            modes.CBC(iv.encode()),
        )
        decryptor = cipher.decryptor()
        binary = decryptor.update(binary) + decryptor.finalize()
    try:
        binary = zlib.decompress(binary)
    except Exception as ex:  # noqa: BLE001
        raise MapDecodeError(f"zlib : {ex}") from ex
    if len(binary) < HEADER_SIZE:
        raise MapDecodeError("trame trop courte")
    width, height = struct.unpack_from("<HH", binary, 19)
    image_end = HEADER_SIZE + width * height
    if len(binary) <= image_end:
        return binary, {}
    try:
        return binary, json.loads(binary[image_end:].decode("utf-8"))
    except Exception as ex:  # noqa: BLE001
        raise MapDecodeError(f"JSON : {ex}") from ex


def decode_map_json(raw: str, iv: str | None = None) -> dict:
    """Décode une trame de carte et renvoie son JSON. Lève MapDecodeError sinon."""
    return decode_frame(raw, iv)[1]


def rooms_from_map_json(payload: dict) -> list[dict] | None:
    """[{id, name, type, index}] d'après seg_inf, ou None si la trame n'en contient pas.

    La carte courante ne porte pas toujours seg_inf : la carte enregistrée, qui
    décrit les pièces, est alors incluse dans le champ « rism » (trame base64 non
    chiffrée, cf. map.py de Tasshack, decode_saved_map).
    """
    seg_inf = payload.get("seg_inf")
    if not isinstance(seg_inf, dict) and isinstance(payload.get("rism"), str):
        return rooms_from_map_json(decode_map_json(payload["rism"]))
    if not isinstance(seg_inf, dict):
        return None
    rooms = []
    for seg_id, seg in seg_inf.items():
        if not isinstance(seg, dict):
            continue
        name = None
        if seg.get("name"):
            try:
                name = base64.b64decode(seg["name"]).decode("utf-8")
            except Exception:  # noqa: BLE001
                name = str(seg["name"])
        rooms.append(
            {
                "id": int(seg_id),
                "name": name,
                "type": int(seg.get("type") or 0),
                "index": int(seg.get("index") or 0),
            }
        )
    return sorted(rooms, key=lambda r: r["id"])
