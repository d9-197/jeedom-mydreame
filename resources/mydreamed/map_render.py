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

import io
import math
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


def render_png(current: Frame, saved: Frame | None, rooms: list[dict] | None, room_label) -> bytes | None:
    """PNG de la carte, ou None si elle est vide.

    current : trame courante (robot, base, trajet). saved : carte enregistrée
    (champ « rism »), qui porte les pièces ; à défaut l'image de current est utilisée.
    room_label(room) -> texte affiché au centre de la pièce.
    """
    version = map_version(current.payload)
    base = saved if saved is not None and saved.width * saved.height > 0 else current
    if base.width * base.height == 0:
        return None
    types = pixel_types(base, version)
    if not any(types):
        return None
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

    def to_img(x: float, y: float) -> tuple[float, float]:
        # MapImageDimensions.to_img(original=True) de Tasshack, puis recadrage et échelle
        offset = base.grid / 2
        ix = (x - (base.left - offset)) / base.grid
        iy = ((h * base.grid - 1) - (y - (base.top - offset))) / base.grid
        return ((ix - min_x) * SCALE + PADDING, (iy - min_y) * SCALE + PADDING)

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

    # Base : plus grande que le robot pour rester visible quand il est dessus
    if current.charger is not None:
        cx, cy = to_img(current.charger[0], current.charger[1])
        r = max(8, longest / 45)
        draw.rounded_rectangle([cx - r, cy - r, cx + r, cy + r], radius=r // 2, fill=COLOR_CHARGER,
                               outline=(255, 255, 255, 255), width=max(2, round(longest / 400)))

    # Robot (cercle et trait vers l'avant ; angle en degrés, y inversé à l'écran)
    if current.robot is not None:
        rx, ry = to_img(current.robot[0], current.robot[1])
        r = max(6, longest / 80)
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

    # Noms des pièces, après la rotation pour rester lisibles
    if rooms:
        draw = ImageDraw.Draw(canvas, "RGBA")
        font = _font(max(14, round(longest / 38)))
        for room in rooms:
            s = sums.get(int(room.get("id", -1)))
            if not s or not s[2]:
                continue
            text = room_label(room)
            if not text:
                continue
            px = (s[0] / s[2] - min_x + 0.5) * SCALE + PADDING
            py = (s[1] / s[2] - min_y + 0.5) * SCALE + PADDING
            px, py = rotate(px, py)
            box = draw.textbbox((px, py), text, font=font, anchor="mm")
            draw.rounded_rectangle([box[0] - 3, box[1] - 2, box[2] + 3, box[3] + 2], radius=3, fill=COLOR_TEXT_BG)
            draw.text((px, py), text, font=font, fill=COLOR_TEXT, anchor="mm")

    out = io.BytesIO()
    canvas.save(out, format="PNG")
    return out.getvalue()
