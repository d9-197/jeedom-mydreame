"""Fabrique une carte de test (PNG + zones JSON) avec map_render.py du démon.

Usage : python3 -I make_map.py <dossier de sortie> [rotation]
Carte fictive : 3 pièces, une base, un robot, un trajet, une zone interdite,
une zone sans serpillière et un mur virtuel.
"""

import base64
import json
import os
import struct
import sys
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "resources", "mydreamed"))
from map_render import Frame, render_png  # noqa: E402

W, H = 100, 80


def frame(pixels: bytes, payload: dict, robot=(0, 0, 0), charger=(32767, 32767, 32767)) -> Frame:
    header = struct.pack("<hhbhhhhhhhhhhh", 1, 0, ord("I"), *robot, *charger, 50, W, H, -2500, -2000)
    return Frame(header + pixels, payload)


def main() -> None:
    out_dir = sys.argv[1]
    rotation = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    pixels = bytearray(W * H)
    for y in range(H):
        for x in range(W):
            if 5 <= x < W - 5 and 5 <= y < 75:
                room = 1 if x < 40 else (2 if y < 40 else 3)
                border = x in (5, W - 6, 40) or y in (5, 74) or (x > 40 and y == 40)
                pixels[y * W + x] = (0x80 | room) if border else room
    seg_inf = {
        "1": {"name": base64.b64encode("Séjour".encode()).decode(), "nei_id": [2, 3]},
        "2": {"type": 4, "nei_id": [1, 3]},
        "3": {"type": 15, "index": 1, "nei_id": [1, 2]},
    }
    saved = frame(bytes(pixels), {"seg_inf": seg_inf})
    current = frame(bytes(W * H), {
        "mra": rotation,
        "tr": "M-1000,-500L200,0L0,300L500,0",
        "vw": {"rect": [[-2000, 500, -1000, 1200]], "mop": [[500, -1500, 1500, -800, 30]],
               "line": [[0, 500, 1500, 500]]},
    }, robot=(-1500, -1500, 90), charger=(-1500, -1500, 90))
    rooms = [{"id": 1, "name": "Séjour"}, {"id": 2, "name": "Cuisine"}, {"id": 3, "name": "Chambre 2"}]
    png, zones = render_png(current, saved, rooms, lambda r: r["name"])
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "map.png"), "wb") as handle:
        handle.write(png)
    with open(os.path.join(out_dir, "map.json"), "w") as handle:
        json.dump(zones, handle)


if __name__ == "__main__":
    main()
