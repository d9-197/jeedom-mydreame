"""Image PNG de la carte d'un robot Dreame.

Décodage repris de dreame/map.py de Tasshack (DreameVacuumMapDecoder :
decode_map_partial, decode_map_data_from_partial, render_map), réduit à :
pièces colorées, murs, sol, base, robot et trajet. Pas de tapis, d'obstacles,
de zones interdites ni de meubles.

Une trame décodée (voir rooms.decode_frame) donne un en-tête de 27 octets
(position du robot et de la base, taille de grille, largeur, hauteur, origine),
une image d'un octet par case (ligne 0 = bas de la carte) et un JSON.
"""

from __future__ import annotations

import base64
import io
import math
from collections import deque
import re
import struct

from PIL import Image, ImageDraw, ImageFont

# Types de case, mêmes valeurs que MapPixelType (dreame/types.py)
OUTSIDE = 0
WALL = 255
FLOOR = 254
NEW_SEGMENT = 253
UNKNOWN = 252

# Couleurs de MapRendererColorScheme (dreame/types.py)
COLOR_OUTSIDE = (0, 0, 0, 0)
COLOR_WALL = (159, 159, 159, 255)
COLOR_FLOOR = (221, 221, 221, 255)
COLOR_NEW_SEGMENT = (153, 191, 255, 255)
# Les deux premières viennent de Tasshack ; ses deux bleus étant proches, les
# autres sont choisies pour bien se distinguer entre pièces voisines.
COLOR_SEGMENTS = (
    (171, 199, 248, 255),  # bleu
    (249, 224, 125, 255),  # jaune
    (184, 217, 141, 255),  # vert
    (244, 177, 160, 255),  # saumon
    (205, 180, 235, 255),  # mauve
)
COLOR_PATH = (255, 255, 255, 255)
COLOR_ROBOT = (255, 255, 255, 255)
COLOR_ROBOT_OUTLINE = (60, 60, 60, 255)
COLOR_CHARGER = (52, 199, 89, 255)
COLOR_TEXT = (40, 40, 40, 255)
COLOR_TEXT_BG = (255, 255, 255, 190)
# Zones interdites, zones sans serpillière et murs virtuels (MapRendererColorScheme)
COLOR_NO_GO = (177, 0, 0, 50)
COLOR_NO_GO_OUTLINE = (199, 0, 0, 200)
COLOR_NO_MOP = (170, 47, 255, 50)
COLOR_NO_MOP_OUTLINE = (153, 0, 210, 200)
COLOR_VIRTUAL_WALL = (199, 0, 0, 200)

# Taille visée pour le plus grand côté de l'image (le widget l'affiche réduite
# de moitié environ) ; l'échelle (pixels par case) en découle.
TARGET_SIZE = 1000
PADDING = 12
NO_POSITION = 32767
FONT_PATHS = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
)


class Frame:
    """Une trame de carte décodée."""

    def __init__(self, binary: bytes, payload: dict) -> None:
        (
            self.map_id,
            self.frame_id,
            self.frame_type,
            rx, ry, ra,
            cx, cy, ca,
            self.grid,
            self.width,
            self.height,
            self.left,
            self.top,
        ) = struct.unpack_from("<hhbhhhhhhhhhhh", binary, 0)
        self.pixels = binary[27:27 + self.width * self.height]
        self.payload = payload
        self.robot = None if NO_POSITION in (rx, ry, ra) or payload.get("nr") else (rx, ry, ra)
        self.charger = None if NO_POSITION in (cx, cy) or ca == NO_POSITION or payload.get("nc") else (cx, cy, ca)
        robot = payload.get("robot")
        if self.robot is not None and isinstance(robot, list) and len(robot) > 1:
            self.robot = (robot[0], robot[1], self.robot[2])
        charger = payload.get("charger")
        if self.charger is not None and isinstance(charger, list) and len(charger) > 1:
            self.charger = (charger[0], charger[1], self.charger[2])
        origin = payload.get("origin")
        if isinstance(origin, list) and len(origin) > 1:
            self.left, self.top = origin[0], origin[1]

    @property
    def is_full(self) -> bool:
        """Trame complète (I) et non différentielle (P)."""
        return self.frame_type == ord("I")


def _lut(version: int, frame_map: bool, saved_map_status: int) -> bytes:
    """Table octet brut -> type de case, selon les règles de decode_map_data_from_partial (trames I)."""
    table = bytearray(256)
    for pixel in range(1, 256):
        if version == 3:
            segment_id = pixel & 0x1F
            wall = (pixel >> 5) & 0x03
            if segment_id == 0:
                value = OUTSIDE
            elif segment_id == 31:
                if wall == 3:
                    value = 200 + segment_id
                elif wall > 0:
                    value = WALL
                else:
                    value = NEW_SEGMENT if saved_map_status in (0, 1) else FLOOR
            elif wall == 3:
                value = 200 + segment_id
            elif wall > 0:
                value = 100 + segment_id
            else:
                value = segment_id
        elif frame_map:
            segment_id = pixel >> 2
            if 0 < segment_id < 64:
                value = {63: WALL, 62: FLOOR, 61: UNKNOWN}.get(segment_id, segment_id)
            else:
                low = pixel & 0x3F
                value = NEW_SEGMENT if low in (1, 3) else WALL if low == 2 else OUTSIDE
        elif saved_map_status in (0, 1):
            low = pixel & 0x3F
            value = NEW_SEGMENT if low in (1, 3) else WALL if low == 2 else OUTSIDE
        elif saved_map_status == 2:
            low = pixel & 0x3F
            value = OUTSIDE if low == 0 else WALL if low == 2 else NEW_SEGMENT
        else:
            segment_id = pixel & 0x3F
            if pixel >> 7:
                value = (100 + segment_id) if segment_id else WALL
            else:
                value = segment_id
        table[pixel] = value
    return bytes(table)


def map_version(payload: dict) -> int:
    """3 pour les cartes « nouvelle génération » (même test que decode_map_partial), sinon 1."""
    return 3 if any(k in payload for k in ("saveMapId", "cover", "diff", "curtain")) else 1


def pixel_types(frame: Frame, version: int) -> bytes:
    frame_map = frame.payload.get("fsm") == 1
    status = frame.payload.get("ris", -1)
    try:
        status = int(status)
    except (TypeError, ValueError):
        status = -1
    return frame.pixels.translate(_lut(version, frame_map, status))


def _adjacent_segments(types: bytes, w: int, h: int, reach: int = 3) -> set[tuple[int, int]]:
    """Paires de pièces séparées par moins de reach cases (mur compris), à droite ou au-dessus."""
    pairs = set()
    for index, value in enumerate(types):
        if not 0 < value < 64:
            continue
        x, y = index % w, index // w
        for step in range(1, reach + 1):
            if x + step < w:
                other = types[index + step]
                if 0 < other < 64 and other != value:
                    pairs.add((value, other))
            if y + step < h:
                other = types[index + step * w]
                if 0 < other < 64 and other != value:
                    pairs.add((value, other))
    return pairs


def _segment_colors(segment_ids: set[int], seg_inf: dict | None, pairs=()) -> dict[int, int]:
    """Indice de couleur par pièce : deux pièces voisines n'ont pas la même couleur si possible.

    Voisinage : nei_id de seg_inf, complété par les pièces proches sur l'image.
    """
    neighbours: dict[int, set[int]] = {i: set() for i in segment_ids}
    for a, b in pairs:
        if a in neighbours and b in neighbours:
            neighbours[a].add(b)
            neighbours[b].add(a)
    for key, info in (seg_inf or {}).items():
        try:
            seg_id = int(key)
        except ValueError:
            continue
        if seg_id not in neighbours or not isinstance(info, dict):
            continue
        for other in info.get("nei_id") or []:
            try:
                other = int(other)
            except (TypeError, ValueError):
                continue
            if other in neighbours:
                neighbours[seg_id].add(other)
                neighbours[other].add(seg_id)
    colors: dict[int, int] = {}
    for seg_id in sorted(segment_ids, key=lambda s: (-len(neighbours[s]), s)):
        used = {colors[n] for n in neighbours[seg_id] if n in colors}
        free = [c for c in range(len(COLOR_SEGMENTS)) if c not in used]
        colors[seg_id] = free[0] if free else seg_id % len(COLOR_SEGMENTS)
    return colors


def _palette(colors: dict[int, int]) -> list[int]:
    palette = []
    for value in range(256):
        if value == OUTSIDE or 200 < value < 232:
            color = COLOR_OUTSIDE
        elif value in (WALL,) or 100 < value < 200:
            color = COLOR_WALL
        elif value in (FLOOR, UNKNOWN):
            color = COLOR_FLOOR
        elif value == NEW_SEGMENT:
            color = COLOR_NEW_SEGMENT
        elif 0 < value < 64:
            color = COLOR_SEGMENTS[colors.get(value, value % len(COLOR_SEGMENTS))]
        else:
            color = COLOR_NEW_SEGMENT
        palette.extend(color)
    return palette


def _font(size: int):
    for path in FONT_PATHS:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size)
    except TypeError:  # Pillow < 10.1
        return ImageFont.load_default()


def _parse_path(text: str | None) -> list[tuple[str, int, int]]:
    """Trajet « tr » : M/S/W/L absolus démarrent un tronçon, L relatif le prolonge (cf. map.py)."""
    points = []
    if not text:
        return points
    x = y = 0
    for match in re.finditer(r"([MWSLl])(-?\d+),(-?\d+)", text):
        op, dx, dy = match.group(1), int(match.group(2)), int(match.group(3))
        if op == "L":
            x, y = x + dx, y + dy
        else:
            x, y = dx, dy
            op = "L" if op == "l" else op
        points.append((op, x, y))
    return points


def _inner_distance(types: bytes, w: int, h: int) -> list[int]:
    """Distance (en cases, 4-voisinage) de chaque case de pièce au bord de sa pièce."""
    dist = [-1] * (w * h)
    queue = deque()
    for index, value in enumerate(types):
        if not 0 < value < 64:
            continue
        x, y = index % w, index // w
        edge = x == 0 or y == 0 or x == w - 1 or y == h - 1
        if not edge:
            edge = (types[index - 1] != value or types[index + 1] != value
                    or types[index - w] != value or types[index + w] != value)
        if edge:
            dist[index] = 0
            queue.append(index)
    while queue:
        index = queue.popleft()
        value, x = types[index], index % w
        for n in (index - 1 if x > 0 else -1, index + 1 if x < w - 1 else -1, index - w, index + w):
            if 0 <= n < w * h and dist[n] < 0 and types[n] == value:
                dist[n] = dist[index] + 1
                queue.append(n)
    return dist


def _overlaps(box, boxes) -> bool:
    return any(box[0] < b[2] and b[0] < box[2] and box[1] < b[3] and b[1] < box[3] for b in boxes)


# Octet de type de case -> numéro de pièce (0 hors pièce), pour la grille des zones.
_ROOM_ONLY = bytes(v if 0 < v < 64 else 0 for v in range(256))


def render_png(current: Frame, saved: Frame | None, rooms: list[dict] | None, room_label):
    """(PNG de la carte, zones des pièces), ou (None, None) si elle est vide.

    Les zones servent au widget pour savoir quelle pièce est sous le clic :
    {"width", "height", "scale", "padding", "cells"} où cells (base64) donne le
    numéro de pièce de chaque case, ligne par ligne, dans le sens de l'image ;
    la case (cx, cy) couvre les pixels padding + c * scale à padding + (c + 1) * scale.

    current : trame courante (robot, base, trajet). saved : carte enregistrée
    (champ « rism »), qui porte les pièces ; à défaut l'image de current est utilisée.
    room_label(room) -> texte affiché au centre de la pièce.
    """
    version = map_version(current.payload)
    base = saved if saved is not None and saved.width * saved.height > 0 else current
    if base.width * base.height == 0:
        return None, None
    types = pixel_types(base, version)
    if not any(types):
        return None, None
    w, h = base.width, base.height

    # Bornes et centre de chaque pièce (ligne 0 des données = bas de la carte)
    segment_ids: set[int] = set()
    sums: dict[int, list[int]] = {}
    min_x, min_y, max_x, max_y = w, h, -1, -1
    for index, value in enumerate(types):
        if value == OUTSIDE or 200 < value < 232:
            continue
        x, y = index % w, h - 1 - index // w
        min_x, max_x, min_y, max_y = min(min_x, x), max(max_x, x), min(min_y, y), max(max_y, y)
        if 0 < value < 64:
            segment_ids.add(value)
            s = sums.setdefault(value, [0, 0, 0])
            s[0] += x
            s[1] += y
            s[2] += 1

    seg_inf = base.payload.get("seg_inf") if isinstance(base.payload.get("seg_inf"), dict) else None
    image = Image.frombytes("P", (w, h), types)
    colors = _segment_colors(segment_ids, seg_inf, _adjacent_segments(types, w, h))
    image.putpalette(_palette(colors), rawmode="RGBA")
    image = image.transpose(Image.Transpose.FLIP_TOP_BOTTOM).convert("RGBA")
    image = image.crop((min_x, min_y, max_x + 1, max_y + 1))
    SCALE = max(2, min(10, round(TARGET_SIZE / max(image.width, image.height))))
    longest = max(image.width, image.height) * SCALE
    image = image.resize((image.width * SCALE, image.height * SCALE), Image.Resampling.NEAREST)
    canvas = Image.new("RGBA", (image.width + 2 * PADDING, image.height + 2 * PADDING), COLOR_OUTSIDE)
    canvas.paste(image, (PADDING, PADDING))
    draw = ImageDraw.Draw(canvas, "RGBA")

    def to_img(x: float, y: float, offset: float | None = None) -> tuple[float, float]:
        # MapImageDimensions.to_img de Tasshack, puis recadrage et échelle. Décalage
        # d'une demi-case (original=True) pour le trajet, le robot et la base ;
        # aucun pour les zones et murs virtuels (Area.to_img, Line.to_img).
        if offset is None:
            offset = base.grid / 2
        ix = (x - (base.left - offset)) / base.grid
        iy = ((h * base.grid - 1) - (y - (base.top - offset))) / base.grid
        return ((ix - min_x) * SCALE + PADDING, (iy - min_y) * SCALE + PADDING)

    # Zones et murs virtuels : champ « vw » de la trame courante, sinon de la carte
    # enregistrée (même lecture que parse_areas / parse_lines de Tasshack).
    virtual = current.payload.get("vw") or (saved.payload.get("vw") if saved is not None else None)
    if isinstance(virtual, dict):
        line_width = max(2, round(longest / 300))
        for key, fill, outline in (("rect", COLOR_NO_GO, COLOR_NO_GO_OUTLINE),
                                   ("mop", COLOR_NO_MOP, COLOR_NO_MOP_OUTLINE)):
            for area in virtual.get(key) or []:
                try:
                    x0, x1 = sorted((float(area[0]), float(area[2])))
                    y0, y1 = sorted((float(area[1]), float(area[3])))
                    angle = float(area[4]) if len(area) > 4 and area[4] else 0.0
                except (TypeError, ValueError, IndexError):
                    continue
                corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
                if angle:  # rectangle tourné autour de son centre (Area.to_img)
                    theta = -angle * math.pi / 180
                    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
                    corners = [
                        ((px - cx) * math.cos(theta) + (py - cy) * math.sin(theta) + cx,
                         -(px - cx) * math.sin(theta) + (py - cy) * math.cos(theta) + cy)
                        for px, py in corners
                    ]
                draw.polygon([to_img(px, py, 0) for px, py in corners], fill=fill, outline=outline, width=line_width)
        for wall in virtual.get("line") or []:
            try:
                draw.line([to_img(float(wall[0]), float(wall[1]), 0), to_img(float(wall[2]), float(wall[3]), 0)],
                          fill=COLOR_VIRTUAL_WALL, width=line_width * 2)
            except (TypeError, ValueError, IndexError):
                continue

    # Trajet
    segment: list[tuple[float, float]] = []
    strokes = []
    for op, x, y in _parse_path(current.payload.get("tr")):
        if op != "L" and segment:
            strokes.append(segment)
            segment = []
        segment.append(to_img(x, y))
    if segment:
        strokes.append(segment)
    for stroke in strokes:
        if len(stroke) > 1:
            draw.line(stroke, fill=COLOR_PATH, width=max(2, round(longest / 300)), joint="curve")

    marker_sizes = (max(8, longest / 45), max(6, longest / 80))  # demi-tailles base, robot

    # Base : plus grande que le robot pour rester visible quand il est dessus
    if current.charger is not None:
        cx, cy = to_img(current.charger[0], current.charger[1])
        r = marker_sizes[0]
        draw.rounded_rectangle([cx - r, cy - r, cx + r, cy + r], radius=r // 2, fill=COLOR_CHARGER,
                               outline=(255, 255, 255, 255), width=max(2, round(longest / 400)))

    # Robot (cercle et trait vers l'avant ; angle en degrés, y inversé à l'écran)
    if current.robot is not None:
        rx, ry = to_img(current.robot[0], current.robot[1])
        r = marker_sizes[1]
        draw.ellipse([rx - r, ry - r, rx + r, ry + r], fill=COLOR_ROBOT, outline=COLOR_ROBOT_OUTLINE, width=max(2, round(longest / 400)))
        angle = math.radians(current.robot[2])
        draw.line([rx, ry, rx + math.cos(angle) * r, ry - math.sin(angle) * r], fill=COLOR_ROBOT_OUTLINE, width=max(2, round(longest / 300)))

    # Rotation choisie dans l'application (« mra »), comme render_map de Tasshack
    rotation = current.payload.get("mra", base.payload.get("mra", 0))
    transpose = {90: Image.Transpose.ROTATE_90, 180: Image.Transpose.ROTATE_180,
                 270: Image.Transpose.ROTATE_270}.get(int(rotation or 0))
    size_before = canvas.size
    if transpose is not None:
        canvas = canvas.transpose(transpose)

    def rotate(px: float, py: float) -> tuple[float, float]:
        cw, ch = size_before
        if transpose == Image.Transpose.ROTATE_90:  # sens antihoraire
            return py, cw - px
        if transpose == Image.Transpose.ROTATE_180:
            return cw - px, ch - py
        if transpose == Image.Transpose.ROTATE_270:
            return ch - py, px
        return px, py

    # Noms des pièces, après la rotation pour rester lisibles. Chaque nom est
    # placé au point de la pièce le plus éloigné de ses bords qui ne chevauche
    # pas un nom déjà posé ; à défaut la police est réduite. Les petites pièces
    # passent en premier, elles ont le moins de places possibles.
    if rooms:
        draw = ImageDraw.Draw(canvas, "RGBA")
        size = max(14, round(longest / 38))
        fonts = [_font(size), _font(max(10, round(size * 0.8))), _font(max(9, round(size * 0.65)))]
        dist = _inner_distance(types, w, h)
        candidates: dict[int, list[tuple[int, int, int]]] = {}
        for index, d in enumerate(dist):
            if d > 0:
                candidates.setdefault(types[index], []).append((d, index % w, h - 1 - index // w))
        placed: list[tuple[float, float, float, float]] = []
        for marker, radius in ((current.charger, marker_sizes[0]), (current.robot, marker_sizes[1])):
            if marker is not None:  # pas d'étiquette sur la base ni sur le robot
                mx, my = rotate(*to_img(marker[0], marker[1]))
                placed.append((mx - radius, my - radius, mx + radius, my + radius))
        labelled = []
        for room in rooms:
            seg_id = int(room.get("id", -1))
            text = room_label(room)
            points = candidates.get(seg_id)
            if not text or not points:
                continue
            # Plus loin des bords d'abord ; à égalité, plus près du centre de la pièce
            c = sums.get(seg_id) or [0, 0, 1]
            cx, cy = c[0] / c[2], c[1] / c[2]
            points.sort(key=lambda p: (-p[0], (p[1] - cx) ** 2 + (p[2] - cy) ** 2))
            step = max(1, len(points) // 300)  # 300 essais au plus par pièce
            labelled.append((len(points), seg_id, text, points[::step]))
        labelled.sort(key=lambda item: item[0])
        swapped = transpose in (Image.Transpose.ROTATE_90, Image.Transpose.ROTATE_270)
        cw, ch = canvas.size

        def in_room(seg_id: int, ux: float, uy: float) -> bool:
            gx = int((ux - PADDING) / SCALE + min_x)
            gy = int((uy - PADDING) / SCALE + min_y)
            if not (0 <= gx < w and 0 <= gy < h):
                return False
            return types[(h - 1 - gy) * w + gx] in (seg_id, 100 + seg_id)

        def try_place(seg_id, text, points, font, inside):
            left, top, right, bottom = draw.textbbox((0, 0), text, font=font, anchor="mm")
            half_w, half_h = (right - left) / 2 + 3, (bottom - top) / 2 + 2
            if swapped:  # dimensions de l'étiquette vues dans la carte avant rotation
                half_w, half_h = half_h, half_w
            for _d, x, y in points:
                ux, uy = (x - min_x + 0.5) * SCALE + PADDING, (y - min_y + 0.5) * SCALE + PADDING
                if inside and not all(
                    in_room(seg_id, ux + dx * half_w, uy + dy * half_h)
                    for dx in (-1, 0, 1) for dy in (-1, 1)
                ):
                    continue
                px, py = rotate(ux, uy)
                box = draw.textbbox((px, py), text, font=font, anchor="mm")
                box = (box[0] - 3, box[1] - 2, box[2] + 3, box[3] + 2)
                if box[0] < 0 or box[1] < 0 or box[2] > cw or box[3] > ch or _overlaps(box, placed):
                    continue
                return px, py, box, font
            return None

        for _area, seg_id, text, points in labelled:
            # 1) dans la pièce, taille décroissante ; 2) n'importe où sans chevauchement
            choice = None
            for inside in (True, False):
                for font in fonts:
                    choice = try_place(seg_id, text, points, font, inside)
                    if choice:
                        break
                if choice:
                    break
            if choice is None:  # aucune place libre : au centre, en petit
                _d, x, y = points[0]
                px, py = rotate((x - min_x + 0.5) * SCALE + PADDING, (y - min_y + 0.5) * SCALE + PADDING)
                box = draw.textbbox((px, py), text, font=fonts[-1], anchor="mm")
                choice = (px, py, (box[0] - 3, box[1] - 2, box[2] + 3, box[3] + 2), fonts[-1])
            px, py, box, font = choice
            placed.append(box)
            draw.rounded_rectangle(box, radius=3, fill=COLOR_TEXT_BG)
            draw.text((px, py), text, font=font, fill=COLOR_TEXT, anchor="mm")

    zone = Image.frombytes("L", (w, h), types.translate(_ROOM_ONLY))
    zone = zone.transpose(Image.Transpose.FLIP_TOP_BOTTOM).crop((min_x, min_y, max_x + 1, max_y + 1))
    if transpose is not None:
        zone = zone.transpose(transpose)
    zones = {
        "width": zone.width,
        "height": zone.height,
        "scale": SCALE,
        "padding": PADDING,
        "cells": base64.b64encode(zone.tobytes()).decode(),
        # Pixel de l'image -> coordonnées du robot (mm), pour les zones, points et lignes
        # tracés dans le widget : d'abord annuler la rotation (taille avant rotation
        # width0 x height0), puis x = ax * px + bx, y = ay * py + by (cf. to_img, sans décalage).
        "transform": {
            "rotation": int(rotation or 0) if transpose is not None else 0,
            "width0": size_before[0],
            "height0": size_before[1],
            "ax": base.grid / SCALE,
            "bx": base.left + (min_x - PADDING / SCALE) * base.grid,
            "ay": -base.grid / SCALE,
            "by": (h * base.grid - 1) + base.top - (min_y - PADDING / SCALE) * base.grid,
        },
    }

    out = io.BytesIO()
    canvas.save(out, format="PNG")
    return out.getvalue(), zones
