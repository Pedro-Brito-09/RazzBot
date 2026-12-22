"""Image cards drawn with Pillow, in the Party Chaos menu style.

The designs are authored as HTML/CSS (torn paper strips, chunky outlined
lettering, a sky scene) and redrawn here by hand, because a headless browser
doesn't fit in the VPS's memory budget. Coordinates are written in the
design's CSS pixels and scaled by SCALE when drawn, so the numbers can be
checked against the HTML template directly.

Everything here is synchronous and CPU-bound: call it through
asyncio.to_thread so a render never blocks the gateway.
"""

import functools
import io
import math
import os
import threading
from datetime import datetime, timezone

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
SCALE = 2
# Polygons and rounded corners are drawn this many times larger and scaled
# down, since Pillow draws them without antialiasing.
SUPERSAMPLE = 4

DISPLAY = "LuckiestGuy-Regular.ttf"
HAND = "PatrickHand-Regular.ttf"
WHITE = (255, 255, 255, 255)
# rgba(20,20,60,0.25), the design's hard drop shadow.
SHADOW = (20, 20, 60, 64)

# Torn-edge outlines from the template, as clip-path percentages.
CLIP_BANNER = ((2, 0), (98, 0), (100, 18), (97, 40), (100, 62), (98, 100),
               (2, 100), (0, 80), (2.5, 58), (0, 36), (2, 14))
CLIP_STARS = ((2, 0), (98, 0), (100, 18), (97.5, 40), (100, 62), (98, 100),
              (2, 100), (0, 80), (2.5, 58), (0, 36), (2, 14))
CLIP_TAG = ((3, 0), (97, 0), (100, 20), (96, 45), (100, 70), (97, 100),
            (3, 100), (0, 78), (4, 52), (0, 26))
CLIP_MEDAL = ((4, 0), (96, 0), (100, 22), (95, 48), (100, 74), (96, 100),
              (4, 100), (0, 76), (5, 50), (0, 24))
CLIP_STAT = ((3, 0), (97, 0), (100, 20), (96.5, 45), (100, 70), (97, 100),
             (3, 100), (0, 78), (3.5, 52), (0, 26))


def px(value):
    """Design pixels to output pixels."""
    return round(value * SCALE)


def rgba(hex_color, alpha=255):
    hex_color = hex_color.lstrip("#")
    return (int(hex_color[0:2], 16), int(hex_color[2:4], 16),
            int(hex_color[4:6], 16), alpha)


@functools.lru_cache(maxsize=None)
def load_font(face, size):
    """A font from assets/fonts. `face` is a file, or (file, named weight)
    for a variable font, e.g. ("effects/JosefinSans-Variable.ttf", "Bold")."""
    file, weight = face if isinstance(face, tuple) else (face, None)
    font = ImageFont.truetype(os.path.join(ASSETS, "fonts", file), px(size))
    if weight:
        font.set_variation_by_name(weight)
    return font


@functools.lru_cache(maxsize=None)
def load_icon(folder, name, size):
    path = os.path.join(ASSETS, folder, f"{name}.png")
    with Image.open(path) as image:
        return image.convert("RGBA").resize((px(size), px(size)), Image.LANCZOS)


class Text:
    """One line of text laid out the way the browser would.

    Sizes are CSS pixels. `stroke` is the -webkit-text-stroke width; with
    paint-order: stroke fill only its outer half shows, so half is drawn.
    `shadow` is a hard text-shadow straight down, in the stroke colour.
    """

    def __init__(self, text, face, size, *, line_height=None, fill=WHITE,
                 stroke=0, stroke_color=None, shadow=0):
        self.text = text
        self.size = size
        self.font = load_font(face, size)
        self.fill = fill
        self.stroke = stroke
        self.stroke_color = stroke_color
        self.shadow = shadow
        ascent, descent = self.font.getmetrics()
        content = (ascent + descent) / SCALE
        self.width = self.font.getlength(text) / SCALE
        self.height = size * line_height if line_height else content
        # The line box centres the font's content area, as CSS half-leading does.
        self.baseline = (self.height - content) / 2 + ascent / SCALE
        # How far right of the box's left edge the pen starts, for fonts
        # whose letters reach left of their origin.
        self.x_offset = 0

    def draw(self, draw, x, y):
        """Draw with the line box's top-left at design point (x, y)."""
        origin = (px(x + self.x_offset), px(y + self.baseline))
        width = round(self.stroke * SCALE / 2)
        if self.shadow:
            draw.text((origin[0], origin[1] + px(self.shadow)), self.text,
                      font=self.font, fill=self.stroke_color, anchor="ls",
                      stroke_width=width, stroke_fill=self.stroke_color)
        draw.text(origin, self.text, font=self.font, fill=self.fill,
                  anchor="ls", stroke_width=width, stroke_fill=self.stroke_color)


def shape_mask(width, height, paint):
    """An antialiased L mask; `paint(draw, k)` draws at k output pixels per design pixel."""
    k = SCALE * SUPERSAMPLE
    big = Image.new("L", (round(width * k), round(height * k)), 0)
    paint(ImageDraw.Draw(big), k)
    return big.resize((px(width), px(height)), Image.LANCZOS)


# Masks are only ever read, and most shapes repeat card to card (the eight
# stat strips are one shape), so each is drawn at 8x and scaled down once.
@functools.lru_cache(maxsize=128)
def polygon_mask(width, height, clip):
    def paint(draw, k):
        draw.polygon([(x / 100 * width * k, y / 100 * height * k)
                      for x, y in clip], fill=255)
    return shape_mask(width, height, paint)


@functools.lru_cache(maxsize=32)
def rounded_mask(width, height, radius):
    def paint(draw, k):
        draw.rounded_rectangle((0, 0, width * k - 1, height * k - 1),
                               radius=radius * k, fill=255)
    return shape_mask(width, height, paint)


def clip_to(image, mask):
    """Multiply the image's alpha by the mask, like CSS clip-path."""
    image.putalpha(ImageChops.multiply(image.getchannel("A"), mask))
    return image


def with_drop_shadow(body, offset, pad=12, color=SHADOW):
    """Pad the body and put the design's hard shadow `offset` px below it."""
    pad_px = px(pad)
    layer = Image.new("RGBA", (body.width + 2 * pad_px, body.height + 2 * pad_px),
                      (0, 0, 0, 0))
    if offset:
        shadow = Image.new("RGBA", body.size, color[:3] + (0,))
        shadow.putalpha(body.getchannel("A").point(lambda a: a * color[3] // 255))
        layer.alpha_composite(shadow, (pad_px, pad_px + px(offset)))
    layer.alpha_composite(body, (pad_px, pad_px))
    return layer


def place(canvas, layer, left, top, width, height, rotate=0):
    """Composite a layer so its centre lands on the element box's centre.

    The layer may be padded (for shadows) but must be padded evenly, so its
    centre is the element's. CSS rotates clockwise, Pillow anticlockwise.
    """
    if rotate:
        layer = layer.rotate(-rotate, resample=Image.BICUBIC, expand=True)
    cx, cy = px(left + width / 2), px(top + height / 2)
    x, y = cx - layer.width // 2, cy - layer.height // 2
    # Shapes hanging off the card's top or left edge: cut off what's outside,
    # since older Pillow refuses a negative destination.
    if x < 0 or y < 0:
        layer = layer.crop((max(0, -x), max(0, -y), layer.width, layer.height))
        x, y = max(0, x), max(0, y)
    canvas.alpha_composite(layer, (x, y))


def strip(width, height, color, clip, draw_content=None):
    """A torn paper strip: a coloured box clipped to a ragged outline."""
    body = Image.new("RGBA", (px(width), px(height)), color)
    if draw_content:
        draw_content(body, ImageDraw.Draw(body))
    return clip_to(body, polygon_mask(width, height, clip))


def paste_icon(image, icon, x, y):
    image.alpha_composite(icon, (px(x), px(y)))


# ---------------------------------------------------------------- formatting

def format_count(value):
    """Thousands separators, one decimal only when there is one."""
    if value is None:
        return "—"
    if isinstance(value, float):
        value = round(value, 1)
        if value.is_integer():
            value = int(value)
    return f"{value:,}"


def compact_count(value):
    """1.2M / 34.5K, for numbers too wide for their strip."""
    if not isinstance(value, (int, float)):
        return format_count(value)
    for size, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(value) >= size:
            short = f"{value / size:.1f}".rstrip("0").rstrip(".")
            return f"{short}{suffix}"
    return format_count(value)


def format_date(timestamp):
    moment = datetime.fromtimestamp(timestamp, timezone.utc)
    return f"{moment:%b} {moment.day}, {moment.year}"


def fit_text(text, face, size, max_width, *, min_size, **style):
    """The largest size from `size` down to `min_size` that fits, or None."""
    while size >= min_size:
        candidate = Text(text, face, size, **style)
        if candidate.width <= max_width:
            return candidate
        size -= 1
    return None


def ellipsize(text, face, size, max_width, **style):
    """The text at `size`, its tail cut off with an ellipsis until it fits."""
    if Text(text, face, size, **style).width <= max_width:
        return Text(text, face, size, **style)
    while text and Text(text + "…", face, size, **style).width > max_width:
        text = text[:-1]
    return Text(text.rstrip() + "…", face, size, **style)


# A codepoint no font here has, to learn what each face draws for a missing one.
_MISSING_PROBE = "\U0010FFFD"


@functools.lru_cache(maxsize=4096)
def _has_glyph(face, char):
    font = load_font(face, 20)
    missing = font.getmask(_MISSING_PROBE)
    mask = font.getmask(char)
    return mask.size != missing.size or bytes(mask) != bytes(missing)


def drawable_text(text, face):
    """The text minus characters the face can't draw (emoji, most scripts),
    so they don't come out as boxes. Whitespace is collapsed."""
    kept = "".join(c for c in str(text) if c.isspace() or _has_glyph(face, c))
    return " ".join(kept.split())


# ---------------------------------------------------------------- profile card

CARD_WIDTH, CARD_HEIGHT = 960, 560

# (icon, label, strip colour, outline colour), in grid order.
PROFILE_STATS = (
    ("gamepad", "games played", "#6CC4F4", "#2A78B8"),
    ("trophy", "wins", "#FFD64F", "#A87A00"),
    ("fire", "win streak", "#FFA851", "#C4610F"),
    ("flag", "flags reached", "#FF7A6B", "#C23A2E"),
    ("swords", "kills", "#A57CF7", "#5E37B8"),
    ("skull", "deaths", "#8D9BB8", "#3E4A66"),
    ("trend", "furthest round", "#8BE04E", "#3F8F1E"),
    # Like the others: a light, bright strip in the hue of the icon's outline
    # (#9A4A06), with a mid shade of it outlining the text.
    ("calendar", "login streak", "#F6B85A", "#B6670C"),
)

# (icon, strip colour, outline colour), in the card's left-to-right order.
PROFILE_MEDALS = (
    ("medal-diamond", "#A988D9", "#5E3C93"),
    ("medal-gold", "#FFD64F", "#A87A00"),
    ("medal-silver", "#B3B8C2", "#5E6573"),
    ("medal-bronze", "#D98A5B", "#8F4A1F"),
)


def profile_icon(name, size):
    return load_icon("profile", name, size)


# Roblox's classic chat name colours, in the order its hash indexes them.
ROBLOX_NAME_COLORS = (
    (253, 41, 67),     # Bright red
    (1, 162, 255),     # Bright blue
    (2, 184, 87),      # Earth green
    (107, 50, 124),    # Bright violet
    (218, 133, 65),    # Bright orange
    (245, 205, 48),    # Bright yellow
    (232, 186, 200),   # Light reddish violet
    (215, 197, 154),   # Brick yellow
)


def roblox_name_color(username):
    """The colour Roblox's classic chat gave this username.

    A port of the legacy chat's GetNameValue: character codes summed, with
    the sign flipping every two characters counted from the end.
    """
    data = str(username).encode("utf-8")
    value = 0
    for index, code in enumerate(data, start=1):
        reverse_index = len(data) - index + 1
        if len(data) % 2 == 1:
            reverse_index -= 1
        value += -code if reverse_index % 4 >= 2 else code
    # Python's % is floored like Lua's, so negative sums land the same way.
    return ROBLOX_NAME_COLORS[value % len(ROBLOX_NAME_COLORS)]


def shade(color, factor):
    """Darken (factor < 1) towards black or lighten (> 1) towards white."""
    if factor <= 1:
        return tuple(round(c * factor) for c in color[:3])
    mix = factor - 1
    return tuple(round(c + (255 - c) * mix) for c in color[:3])


def vertical_gradient(width, height, stops):
    """An RGBA image fading through (position 0-1, rgba) stops, top to bottom."""
    column = Image.new("RGBA", (1, height))
    for y in range(height):
        t = y / max(1, height - 1)
        for (t0, c0), (t1, c1) in zip(stops, stops[1:]):
            if t <= t1:
                f = (t - t0) / (t1 - t0) if t1 > t0 else 0
                column.putpixel((0, y), tuple(round(a + (b - a) * f)
                                              for a, b in zip(c0, c1)))
                break
    return column.resize((width, height))


def cover_crop(image, width, height):
    """CSS object-fit: cover. Scale to fill (output pixels), crop the overflow evenly."""
    scale = max(width / image.width, height / image.height)
    size = (max(width, round(image.width * scale)),
            max(height, round(image.height * scale)))
    cover = image.convert("RGBA").resize(size, Image.LANCZOS)
    left, top = (cover.width - width) // 2, (cover.height - height) // 2
    return cover.crop((left, top, left + width, top + height))


def draw_background(canvas, color, image=None):
    """Fill the card: a map thumbnail, or a gradient of the player's colour.

    Returns the colour the footer text should be outlined in.
    """
    width, height = canvas.size
    # The colour goes down first in both cases, so a thumbnail with
    # transparent areas shows it rather than holes in the card.
    canvas.alpha_composite(vertical_gradient(width, height, (
        (0.0, shade(color, 0.85) + (255,)),
        (0.62, color[:3] + (255,)),
        (1.0, shade(color, 1.35) + (255,)),
    )))
    if image is not None:
        canvas.alpha_composite(cover_crop(image, width, height))
        # Darken the bottom edge so the footer reads over any scene.
        canvas.alpha_composite(vertical_gradient(width, height, (
            (0.0, (0, 0, 0, 0)), (0.7, (0, 0, 0, 0)), (1.0, (0, 0, 0, 120)),
        )))
        return (16, 18, 30, 255)

    canvas.alpha_composite(dot_pattern(width, height, shade(color, 0.6) + (64,)))
    return shade(color, 0.4) + (255,)


# Staggered polka dots: one at the tile's corner, one in its middle.
DOT_TILE = 28
DOT_RADIUS = 3.2


def dot_pattern(width, height, fill):
    """A full-size RGBA layer of staggered dots, tiled from one antialiased tile."""
    def paint(draw, k):
        for cx, cy in ((0, 0), (DOT_TILE, 0), (0, DOT_TILE), (DOT_TILE, DOT_TILE),
                       (DOT_TILE / 2, DOT_TILE / 2)):
            draw.ellipse(((cx - DOT_RADIUS) * k, (cy - DOT_RADIUS) * k,
                          (cx + DOT_RADIUS) * k, (cy + DOT_RADIUS) * k), fill=255)
    tile = Image.new("RGBA", (px(DOT_TILE), px(DOT_TILE)), fill[:3] + (0,))
    tile.putalpha(shape_mask(DOT_TILE, DOT_TILE, paint).point(lambda a: a * fill[3] // 255))
    layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    for x in range(0, width, tile.width):
        for y in range(0, height, tile.height):
            layer.paste(tile, (x, y))
    return layer


def framed_avatar(avatar, outer, border, radius, empty, mark_outline):
    """A square avatar in a rounded white frame, `outer` px across.

    `empty` fills the frame behind the picture (and shows through a
    transparent one); a missing avatar gets a question mark outlined in
    `mark_outline`.
    """
    tile = clip_to(solid(outer, outer, WHITE), rounded_mask(outer, outer, radius))
    inner_size = outer - 2 * border
    inner = solid(inner_size, inner_size, rgba(empty))
    if avatar is not None:
        side = min(avatar.size)
        left, top = (avatar.width - side) // 2, (avatar.height - side) // 2
        face = avatar.crop((left, top, left + side, top + side))
        inner.alpha_composite(face.resize(inner.size, Image.LANCZOS))
    else:
        # The profile's 72px mark in its 140px frame, kept in proportion.
        size = round(inner_size * 72 / 140)
        mark = Text("?", DISPLAY, size, line_height=1, stroke=size / 9,
                    stroke_color=rgba(mark_outline))
        mark.draw(ImageDraw.Draw(inner), (inner_size - mark.width) / 2,
                  (inner_size - mark.height) / 2 + size / 18)
    inner = clip_to(inner, rounded_mask(inner_size, inner_size, radius - border))
    tile.alpha_composite(inner, (px(border), px(border)))
    return tile


def draw_avatar(canvas, avatar):
    """The white-framed avatar tile, tilted, with a placeholder if missing."""
    tile = framed_avatar(avatar, 154, 7, 24, "#0F1B33", "#2A3B5E")
    place(canvas, with_drop_shadow(tile, 7), 40, 64, 154, 154, rotate=-5)


def draw_stars_strip(canvas, stars, stars_all_time):
    outline = rgba("#C4610F")
    value = Text(format_count(stars), DISPLAY, 40, line_height=1, stroke=8,
                 stroke_color=outline, shadow=4)
    caption = Text(f"stars · {format_count(stars_all_time)} all time", HAND, 19,
                   line_height=1.1, stroke=4, stroke_color=outline)
    column = value.height + caption.height
    inner = max(56, column)
    width = 16 + 56 + 12 + max(value.width, caption.width) + 24
    height = 10 + inner + 10

    def content(image, draw):
        paste_icon(image, profile_icon("star", 56), 16, 10 + (inner - 56) / 2)
        top = 10 + (inner - column) / 2
        value.draw(draw, 16 + 56 + 12, top)
        caption.draw(draw, 16 + 56 + 12, top + value.height)

    left = CARD_WIDTH - 40 - width
    body = strip(width, height, rgba("#FFA851"), CLIP_STARS, content)
    place(canvas, with_drop_shadow(body, 5), left, 34, width, height, rotate=2)
    return left


# The name banner's text box, in the card's own font at its full size.
NAME_SIZE = 52


def _cap_height(font):
    """Height of a capital H above the baseline, in design pixels."""
    return -font.getbbox("H", anchor="ls")[1] / SCALE


def fit_name_in_face(text, face, room, style, *, size=NAME_SIZE, min_size=20):
    """The name in another font, sized to sit in a `size`-tall name box.

    Fonts differ wildly in proportions, so rather than reuse the card
    font's size, the face is scaled until its capitals stand as tall as
    the card font's do, then shrunk until the name fits the width and its
    ink fits the box's height. The ink is centred in the box, so a font
    with tall flourishes or drips doesn't sit lopsided. Returns None when
    even the smallest size is too wide.
    """
    box = size
    target_cap = _cap_height(load_font(DISPLAY, box))
    for size in range(int(box * 1.6), min_size - 1, -1):
        name = Text(text, face, size, line_height=1, **style)
        if _cap_height(name.font) > target_cap * 1.02:
            continue
        left, top, right, bottom = (v / SCALE for v in name.font.getbbox(text, anchor="ls"))
        ink_height = bottom - top
        # Italic and streaked faces (Faster One) reach left of the pen; start
        # the pen that much further in so nothing slides under the avatar.
        overhang = max(0.0, -left)
        width = max(name.width, right) + overhang
        if width > room or ink_height > box + 4:
            continue
        # Lay it out in the card font's box, ink centred vertically.
        name.width = width
        name.height = box
        name.baseline = (box - ink_height) / 2 - top
        name.x_offset = overhang
        return name
    return None


def draw_name_banner(canvas, username, max_right, with_text=True, face=DISPLAY):
    """The purple name strip. Long names shrink, then lose their tail.

    `face` swaps the name's font -- a username effect plays in the font the
    game gives it. Returns where it landed, so an animated card can redraw
    the name alone.
    """
    outline = rgba("#5E37B8")
    room = max_right - 130 - 74 - 36
    style = dict(line_height=1, stroke=8, stroke_color=outline, shadow=5)
    if face == DISPLAY:
        name = fit_text(username, DISPLAY, NAME_SIZE, room, min_size=30, **style)
    else:
        no_line_height = {k: v for k, v in style.items() if k != "line_height"}
        name = fit_name_in_face(username, face, room, no_line_height)
    if name is None:
        # Too long even small: the card font, cut short.
        name = ellipsize(username, DISPLAY, 30, room, **style)
    width = 74 + name.width + 36
    height = 12 + name.height + 6
    body = strip(width, height, rgba("#A57CF7"), CLIP_BANNER,
                 (lambda image, draw: name.draw(draw, 74, 12)) if with_text else None)
    top = 86 + (52 - name.height) / 2
    layer = with_drop_shadow(body, 5)
    place(canvas, layer, 130, top, width, height)
    # Where place() put the strip itself, inside the padded shadow layer.
    x0 = px(130 + width / 2) - layer.width // 2 + px(12)
    y0 = px(top + height / 2) - layer.height // 2 + px(12)
    return {
        "name": name,
        "box": (x0, y0, x0 + body.width, y0 + body.height),
        "mask": polygon_mask(width, height, CLIP_BANNER),
        "text_at": (74, 12),
        "outline": outline,
    }


def draw_tags(canvas, tags):
    """The small pills under the name: (text, fill, outline, icon name or None)."""
    left = 200
    for text, fill, outline, icon in tags:
        label = Text(text, DISPLAY, 20, stroke=5, stroke_color=rgba(outline))
        if icon:
            # padding 4px 18px 4px 12px, a 30px icon, 6px gap, text nudged 3px down.
            inner = max(30, label.height + 3)
            width = 12 + 30 + 6 + label.width + 18
            height = 4 + inner + 4

            def content(image, draw, label=label, inner=inner, icon=icon):
                paste_icon(image, profile_icon(icon, 30), 12, 4 + (inner - 30) / 2)
                label.draw(draw, 12 + 30 + 6, 4 + (inner - label.height - 3) / 2 + 3)
        else:
            width = 18 + label.width + 18
            height = 7 + label.height + 4

            def content(image, draw, label=label):
                label.draw(draw, 18, 7)
        body = strip(width, height, rgba(fill), CLIP_TAG, content)
        place(canvas, with_drop_shadow(body, 4), left, 170, width, height)
        left += width + 10


# The medal icon inside each medal pill, in design pixels.
MEDAL_ICON_SIZE = 32


def draw_medals(canvas, counts):
    pills = []
    for (icon, fill, outline), count in zip(PROFILE_MEDALS, counts):
        label = Text(format_count(count), DISPLAY, 24, stroke=6,
                     stroke_color=rgba(outline))
        pills.append((icon, fill, label))
    inner = max(24, max(label.height for _, _, label in pills) + 3)
    height = 8 + inner + 8
    widths = [14 + 34 + 7 + label.width + 14 for _, _, label in pills]
    left = CARD_WIDTH - 40 - (sum(widths) + 10 * (len(pills) - 1))
    for (icon, fill, label), width in zip(pills, widths):
        def content(image, draw, icon=icon, label=label):
            # Smaller than the design's 42px (which spilled past the pill and
            # touched its torn edges), centred in its 34px slot.
            paste_icon(image, profile_icon(icon, MEDAL_ICON_SIZE),
                       14 + (34 - MEDAL_ICON_SIZE) / 2, (height - MEDAL_ICON_SIZE) / 2)
            label.draw(draw, 14 + 34 + 7, 8 + (inner - label.height - 3) / 2 + 3)
        body = strip(width, height, rgba(fill), CLIP_MEDAL, content)
        place(canvas, with_drop_shadow(body, 4), left, 190, width, height)
        left += width + 10


def stat_value_text(value, outline, room, size=30, min_size=22):
    """The stat number at the largest size that fits, compacting if needed."""
    style = dict(line_height=1, stroke=7, stroke_color=outline)
    text = value if isinstance(value, str) else format_count(value)
    fitted = fit_text(text, DISPLAY, size, room, min_size=min_size, **style)
    if fitted is None and not isinstance(value, str):
        fitted = fit_text(compact_count(value), DISPLAY, size, room, min_size=18, **style)
    return fitted or Text(text, DISPLAY, 18, **style)


def draw_stat_grid(canvas, values):
    columns, gap_x, gap_y, cell_height = 4, 14, 18, 96
    cell_width = (CARD_WIDTH - 80 - gap_x * (columns - 1)) / columns
    for index, ((icon, label, fill, outline), value) in enumerate(zip(PROFILE_STATS, values)):
        dark = rgba(outline)
        number = stat_value_text(value, dark, cell_width - 14 - 54 - 10 - 14)
        caption = Text(label, HAND, 18, line_height=1.1, stroke=4, stroke_color=dark)

        def content(image, draw, number=number, caption=caption, icon=icon):
            paste_icon(image, profile_icon(icon, 54), 14, (cell_height - 54) / 2)
            top = (cell_height - number.height - caption.height) / 2
            number.draw(draw, 14 + 54 + 10, top)
            caption.draw(draw, 14 + 54 + 10, top + number.height)

        body = strip(cell_width, cell_height, rgba(fill), CLIP_STAT, content)
        row, column = divmod(index, columns)
        left = 40 + column * (cell_width + gap_x)
        top = 264 + row * (cell_height + gap_y)
        place(canvas, with_drop_shadow(body, 5), left, top, cell_width, cell_height)


def draw_footer(canvas, left_text, right_text, dark, *, size=20, inset=40, bottom=20):
    """White footer text with a hard shadow and a soft glow behind it."""
    parts = [Text(t, HAND, size) for t in (left_text, right_text)]
    top = CARD_HEIGHT - bottom - max(p.height for p in parts)
    draw_glowing_text(canvas, [(parts[0], inset, top),
                               (parts[1], CARD_WIDTH - inset - parts[1].width, top)], dark)


def draw_glowing_text(canvas, placed, dark):
    """White text over a hard shadow 2px down and a soft glow, both `dark`:
    the design's text-shadow: 0 2px 0 dark, 0 0 6px dark. `placed` is a list
    of (Text, x, y) in design pixels."""
    # The glow is blurred over just the text's area, not the whole card.
    margin = px(12)
    boxes = [part.font.getbbox(part.text, anchor="ls") for part, _, _ in placed if part.text]
    if not boxes:
        return
    origins = [(px(x), px(y + part.baseline)) for part, x, y in placed if part.text]
    left = max(0, min(ox + b[0] for (ox, _), b in zip(origins, boxes)) - margin)
    top = max(0, min(oy + b[1] for (_, oy), b in zip(origins, boxes)) - margin)
    right = max(ox + b[2] for (ox, _), b in zip(origins, boxes)) + margin
    bottom = max(oy + b[3] for (_, oy), b in zip(origins, boxes)) + margin
    glow = Image.new("RGBA", (right - left, bottom - top), (0, 0, 0, 0))
    glow_draw = ImageDraw.Draw(glow)
    for part, x, y in placed:
        glow_draw.text((px(x) - left, px(y + part.baseline) - top), part.text,
                       font=part.font, fill=dark, anchor="ls")
    canvas.alpha_composite(glow.filter(ImageFilter.GaussianBlur(px(3))), (left, top))
    draw = ImageDraw.Draw(canvas)
    for part, x, y in placed:
        draw.text((px(x), px(y + part.baseline + 2)), part.text, font=part.font,
                  fill=dark, anchor="ls")
        part.draw(draw, x, y)


def open_image(data):
    """Decode image bytes to RGBA, or None for missing or unreadable data."""
    if not data:
        return None
    try:
        with Image.open(io.BytesIO(data)) as image:
            return image.convert("RGBA")
    except Exception:
        return None


def compose_profile_card(*, username, avatar_png=None, tag=None, stars=0,
                         stars_all_time=0, medals=(0, 0, 0, 0), games_played=0,
                         wins=None, win_streak=0, flags_reached=0, kills=0,
                         deaths=0, furthest_round=0, login_streak=0,
                         login_streak_best=0, user_id=None, joined=None,
                         last_seen=None, background_png=None, with_name=True,
                         name_face=DISPLAY):
    """The card as two layers either side of the name: (below, above, banner).

    The avatar tile overlaps the name banner, so an animated name has to go
    between them. With with_name the name is drawn into `below` as usual.
    """
    avatar = open_image(avatar_png)
    background = open_image(background_png)
    size = (px(CARD_WIDTH), px(CARD_HEIGHT))

    below = Image.new("RGBA", size, (0, 0, 0, 0))
    if background is None and avatar is not None:
        # Like the map card: the avatar's two main colours, lightest at the
        # top fading to darkest at the bottom, under the dot pattern.
        colors = sorted(dominant_colors(avatar), key=luma, reverse=True)
        backdrop, footer_outline = map_backdrop(*colors)
        below.alpha_composite(backdrop)
    else:
        # A chosen map thumbnail, or the chat colour when there's no avatar.
        footer_outline = draw_background(below, roblox_name_color(username), background)
    stars_left = draw_stars_strip(below, stars, stars_all_time)
    banner = draw_name_banner(below, username, stars_left - 16, with_text=with_name,
                              face=name_face)

    above = Image.new("RGBA", size, (0, 0, 0, 0))
    draw_avatar(above, avatar)
    if tag:
        draw_tags(above, [(str(tag).upper(), "#C9A6FF", "#7A52CC", None)])
    draw_medals(above, medals)
    draw_stat_grid(above, [
        games_played, wins, win_streak, flags_reached, kills, deaths,
        furthest_round, f"{format_count(login_streak)} / {format_count(login_streak_best)}",
    ])
    # Last seen lives in the message under the card, as a Discord timestamp
    # that stays current; baked into the picture it would go stale.
    left = f"ID {user_id}" if user_id is not None else ""
    right = f"joined {format_date(joined)}" if joined is not None else ""
    draw_footer(above, left, right, footer_outline)

    corners = rounded_mask(CARD_WIDTH, CARD_HEIGHT, 24)
    return clip_to(below, corners), clip_to(above, corners), banner


def render_profile_card(**fields):
    """The /profile card as PNG bytes.

    `medals` is (diamond, gold, silver, bronze). `joined` and `last_seen`
    are Unix timestamps or None. `wins` is None when the board was down.
    `background_png` (a map thumbnail) replaces the backdrop, which is
    otherwise the username's Roblox chat colour.
    """
    below, above, _ = compose_profile_card(**fields)
    below.alpha_composite(above)
    out = io.BytesIO()
    below.save(out, format="PNG", optimize=False, compress_level=6)
    return out.getvalue()


# ---------------------------------------------------------------- map card

# The polaroid: a 606px-wide paper, tilted -3deg, at (38, 50).
POLAROID_LEFT, POLAROID_TOP, POLAROID_WIDTH = 38, 50, 606
# padding 16 + 318 photo + 12 gap + 64 caption row + 14 padding.
POLAROID_HEIGHT = 16 + 318 + 12 + 64 + 14
PHOTO_WIDTH, PHOTO_HEIGHT = POLAROID_WIDTH - 32, 318
CAPTION_TOP = 16 + PHOTO_HEIGHT + 12
# The caption row's padding: 16 paper + 6 row on each side.
CAPTION_LEFT, CAPTION_RIGHT = 22, POLAROID_WIDTH - 22
MAP_PURPLE = "#6B45C9"
# The creator's handle shrinks to stay within this, leaving the map name room.
CREATOR_MAX_WIDTH = 200
CREATOR_MIN_WIDTH = 130
CREATOR_HANDLE_SIZE = 24
CLIP_TAPE = ((3, 0), (97, 0), (100, 25), (96, 50), (100, 75), (97, 100),
             (3, 100), (0, 75), (4, 50), (0, 25))
# The stat column: left 682, right 34, from top 40, 26 apart.
# The template's gap is 26; 16 makes room for the fourth (completions) strip.
MAP_STRIPS_LEFT, MAP_STRIPS_TOP, MAP_STRIPS_GAP = 682, 40, 16
MAP_STRIPS_WIDTH = CARD_WIDTH - MAP_STRIPS_LEFT - 34

# Icon per game mode; unknown modes get the party one.
MAP_MODE_ICONS = {"PARTY": "party"}


def map_icon(name, size):
    return load_icon("map", name, size)


def solid(width, height, color):
    return Image.new("RGBA", (px(width), px(height)), color)


# Without a thumbnail: the design's sky blues. The card fades light to dark,
# the empty photo dark to light, so the two don't read as one gradient.
NO_THUMBNAIL_COLORS = ((180, 222, 255), (47, 127, 224))
NO_THUMBNAIL_PHOTO_COLORS = ((47, 127, 224), (109, 184, 250))
# The empty photo's text outline; its map icon (map-blue) is drawn in it too.
PLACEHOLDER_BLUE = "#1C468F"


# Colours closer than this (RGB distance) count as one when picking the
# backdrop's two, so a mostly-dark picture doesn't fade black to near-black.
MIN_COLOR_DISTANCE = 60


def dominant_colors(image):
    """The picture's two most common colours, (primary, secondary), as RGB.

    Counted on a small copy reduced to a 12-colour palette, with palette
    entries closer than MIN_COLOR_DISTANCE pooled into one: median cut
    splits a big dark area into several near-blacks, each of which would
    otherwise count for less than one small bright area. A one-colour
    picture gets a lighter or darker shade of its colour as the secondary.
    See-through pixels don't count: an avatar headshot's empty background
    would otherwise win as black.
    """
    small = image.convert("RGBA")
    small.thumbnail((96, 96))
    data = small.tobytes()
    opaque = b"".join(data[i:i + 3] for i in range(0, len(data), 4) if data[i + 3] >= 128)
    if opaque:
        small = Image.frombytes("RGB", (len(opaque) // 3, 1), opaque)
    else:
        small = small.convert("RGB")
    palette = small.quantize(colors=12, method=Image.Quantize.MEDIANCUT)
    rgb = palette.getpalette()
    groups = []   # [count, colour of the group's most common entry]
    for count, index in sorted(palette.getcolors(), reverse=True):
        color = tuple(rgb[index * 3:index * 3 + 3])
        group = next((g for g in groups
                      if math.dist(g[1], color) < MIN_COLOR_DISTANCE), None)
        if group:
            group[0] += count
        else:
            groups.append([count, color])
    groups.sort(key=lambda g: g[0], reverse=True)
    primary = groups[0][1]
    if len(groups) > 1:
        return primary, groups[1][1]
    return primary, shade(primary, 1.4 if sum(primary) < 384 else 0.6)


def luma(color):
    """Perceived brightness (Rec. 601), for ordering colours light to dark."""
    return 299 * color[0] + 587 * color[1] + 114 * color[2]


@functools.lru_cache(maxsize=16)
def map_backdrop(primary, secondary, width=CARD_WIDTH, height=CARD_HEIGHT):
    """Primary fading down to secondary under the staggered dot pattern,
    `width` x `height` design pixels. Returns (backdrop, footer outline)."""
    width, height = px(width), px(height)
    backdrop = vertical_gradient(width, height, (
        (0.0, primary[:3] + (255,)), (1.0, secondary[:3] + (255,)),
    ))
    # Dots a shade darker than the colour mid-way, as the profile's are.
    middle = tuple((a + b) // 2 for a, b in zip(primary[:3], secondary[:3]))
    backdrop.alpha_composite(dot_pattern(width, height, shade(middle, 0.6) + (64,)))
    # The white footer text is outlined in the darker colour, deepened, so
    # it still reads where the fade ends near white.
    darker = min(primary[:3], secondary[:3], key=sum)
    return backdrop, shade(darker, 0.4) + (255,)


def draw_photo(paper, thumbnail):
    """The map thumbnail filling the photo, or a dotted sky with the map icon."""
    width, height = px(PHOTO_WIDTH), px(PHOTO_HEIGHT)
    if thumbnail is not None:
        photo = Image.new("RGBA", (width, height), rgba("#0B0B14"))
        photo.alpha_composite(cover_crop(thumbnail, width, height))
    else:
        photo = map_backdrop(*NO_THUMBNAIL_PHOTO_COLORS, PHOTO_WIDTH, PHOTO_HEIGHT)[0].copy()
        paste_icon(photo, map_icon("map-blue", 110), (PHOTO_WIDTH - 110) / 2, 84)
        note = Text("no picture yet", HAND, 26, stroke=6,
                    stroke_color=rgba(PLACEHOLDER_BLUE))
        note.draw(ImageDraw.Draw(photo), (PHOTO_WIDTH - note.width) / 2, 204)
    photo = clip_to(photo, rounded_mask(PHOTO_WIDTH, PHOTO_HEIGHT, 4))
    paper.alpha_composite(photo, (px(16), px(16)))


def round_avatar(avatar):
    """The creator's 44px headshot in a white 4px border and a 3px purple ring,
    58px across. Missing: the placeholder colour with a question mark."""
    ring = clip_to(solid(58, 58, rgba(MAP_PURPLE)), rounded_mask(58, 58, 29))
    white = clip_to(solid(52, 52, WHITE), rounded_mask(52, 52, 26))
    ring.alpha_composite(white, (px(3), px(3)))
    face = solid(44, 44, rgba("#C9A15A"))
    if avatar is not None:
        side = min(avatar.size)
        left, top = (avatar.width - side) // 2, (avatar.height - side) // 2
        square = avatar.crop((left, top, left + side, top + side))
        face.alpha_composite(square.resize(face.size, Image.LANCZOS))
    else:
        mark = Text("?", DISPLAY, 26, line_height=1, stroke=6,
                    stroke_color=rgba("#8A6A2E"))
        mark.draw(ImageDraw.Draw(face), (44 - mark.width) / 2, (44 - mark.height) / 2 + 2)
    ring.alpha_composite(clip_to(face, rounded_mask(44, 44, 22)), (px(7), px(7)))
    return ring


def creator_handle(text, room, face=None):
    """The creator's handle as Text, shrunk to `room`, never cut.

    With `face` (a username effect's font) it's laid out for the animation:
    white with the map name's purple outline, which the effect paints over,
    so a pale effect still reads on the white paper.
    """
    purple = rgba(MAP_PURPLE)
    if face is None:
        return shrink_to_fit(text, DISPLAY, CREATOR_HANDLE_SIZE, room,
                             line_height=1, fill=purple)
    style = map_name_style(CREATOR_HANDLE_SIZE, purple)
    handle = None
    if face != DISPLAY:
        no_line_height = {k: v for k, v in style.items() if k != "line_height"}
        handle = fit_name_in_face(text, face, room, no_line_height,
                                  size=CREATOR_HANDLE_SIZE, min_size=8)
    # The effect's font can't fit it (or is the card's own): the card font.
    return handle or shrink_to_fit(text, DISPLAY, CREATOR_HANDLE_SIZE, room, **style)


def draw_caption(paper, map_name, creator_name, avatar, handle_face=None):
    """The row under the photo: map icon and name left, creator right.

    With `handle_face` the handle is laid out in that font but not drawn.
    Returns the handle and where its box's top-left sits on the paper.
    """
    draw = ImageDraw.Draw(paper)
    purple = rgba(MAP_PURPLE)
    row_mid = CAPTION_TOP + 32

    # Creator first, since the map name gets whatever room it leaves. A
    # long handle shrinks rather than losing its tail.
    by = Text("by", HAND, 17, line_height=1, fill=purple)
    name_left = CAPTION_LEFT + 54 + 14
    # The handle gets up to CREATOR_MAX_WIDTH; if that would leave the map
    # name smaller than 24px, the handle shrinks into less so the name,
    # the card's title, keeps more.
    for creator_room in (CREATOR_MAX_WIDTH, CREATOR_MIN_WIDTH):
        handle = creator_handle(f"@{creator_name}" if creator_name else "unknown",
                                creator_room, handle_face)
        column = max(by.width, handle.width)
        group_left = CAPTION_RIGHT - (52 + 10 + column)
        lines = fit_map_name(map_name, group_left - 14 - name_left, purple)
        if lines[0].size >= 24:
            break
    paper.alpha_composite(round_avatar(avatar), (px(group_left - 3), px(row_mid - 26 - 3)))
    # Luckiest Guy's capitals stand taller than its line box, so the handle
    # sits 3px lower than the template's padding to clear the "y" of "by".
    text_left = group_left + 52 + 10
    text_top = row_mid - (17 + 6 + handle.height) / 2
    by.draw(draw, text_left, text_top)
    handle_at = (text_left, text_top + 17 + 6)
    if handle_face is None:
        handle.draw(draw, *handle_at)

    # In the name's purple, so the icon and the name outline match.
    paste_icon(paper, map_icon("map-purple", 54), CAPTION_LEFT, row_mid - 27)
    # A one-line box is the font size tall plus 6px padding on top, centred
    # in the 64px row, so the text's middle sits 35px down; wrapped lines
    # share that middle.
    gap = {1: 0, 2: 2}.get(len(lines), 1)
    top = CAPTION_TOP + 35 - (sum(line.height for line in lines) + gap) / 2
    for line in lines:
        line.draw(draw, name_left, top)
        top += line.height + gap
    return handle, handle_at


def shrink_to_fit(text, face, size, max_width, *, min_size=8, **style):
    """The text at the largest size that fits, never cut short."""
    return (fit_text(text, face, size, max_width, min_size=min_size, **style)
            or Text(text, face, min_size, **style))


def map_name_style(size, outline):
    """The name's outline and shadow, kept in proportion as it shrinks."""
    k = size / 58
    return dict(line_height=1, stroke=max(2.5, 9 * k), stroke_color=outline,
                shadow=max(1.5, 5 * k))


# (lines, largest size, smallest size), tried in order: the name stays as
# big as it can, and only wraps once one line would get too small.
MAP_NAME_LAYOUTS = ((1, 58, 30), (2, 30, 20), (3, 21, 14))


def _splits(words, lines):
    """Every way to break the words into `lines` consecutive lines."""
    if lines == 1:
        yield [" ".join(words)]
        return
    for i in range(1, len(words) - lines + 2):
        for rest in _splits(words[i:], lines - 1):
            yield [" ".join(words[:i])] + rest


def _widest(parts, size):
    font = load_font(DISPLAY, size)
    return max(font.getlength(part) for part in parts) / SCALE


def fit_map_name(name, room, outline):
    """The map name as one to three lines of Text that fit `room`, never cut.

    Each layout in MAP_NAME_LAYOUTS is tried from its largest size down,
    breaking at the words that keep the widest line narrowest. A name that
    fits none of them takes as many lines as it has words (up to three) at
    whatever size it needs.
    """
    words = name.split()

    def attempt(lines, sizes, force=False):
        for size in sizes:
            best = min(_splits(words, lines), key=lambda parts: _widest(parts, size))
            if force or _widest(best, size) <= room:
                style = map_name_style(size, outline)
                return [Text(part, DISPLAY, size, **style) for part in best]
        return None

    for lines, largest, smallest in MAP_NAME_LAYOUTS:
        if len(words) >= lines:
            fitted = attempt(lines, range(largest, smallest - 1, -1))
            if fitted:
                return fitted
    lines = max(1, min(3, len(words)))
    return (attempt(lines, range(29 if lines == 1 else 13, 4, -1))
            or attempt(lines, [4], force=True))


POLAROID_TILT = -3


def draw_polaroid(canvas, map_name, creator_name, avatar, thumbnail, handle_face=None):
    """Returns draw_caption's (handle, top-left on the paper)."""
    paper = clip_to(solid(POLAROID_WIDTH, POLAROID_HEIGHT, rgba("#FFFDF4")),
                    rounded_mask(POLAROID_WIDTH, POLAROID_HEIGHT, 6))
    draw_photo(paper, thumbnail)
    handle = draw_caption(paper, map_name, creator_name, avatar, handle_face)

    # Padding for the tape, which overhangs the corners, then the two
    # strips of tape, then the whole thing tilts as one.
    pad = 40
    layer = with_drop_shadow(paper, 9, pad=pad)
    tape = strip(120, 34, rgba("#FFF1B5", 217), CLIP_TAPE)
    place(layer, tape, pad - 22, pad - 10, 120, 34, rotate=-32)
    place(layer, tape, pad + POLAROID_WIDTH + 22 - 120, pad - 10, 120, 34, rotate=30)
    place(canvas, layer, POLAROID_LEFT - pad, POLAROID_TOP - pad,
          POLAROID_WIDTH + 2 * pad, POLAROID_HEIGHT + 2 * pad, rotate=POLAROID_TILT)
    return handle


def turn_point(x, y, left, top, width, height, degrees):
    """Where point (x, y) of a box at (left, top) lands once the box turns
    `degrees` (CSS: clockwise) about its centre, in design px."""
    cx, cy = width / 2, height / 2
    theta = math.radians(degrees)
    dx, dy = x - cx, y - cy
    return (left + cx + dx * math.cos(theta) - dy * math.sin(theta),
            top + cy + dx * math.sin(theta) + dy * math.cos(theta))


def paper_to_canvas(x, y):
    """Where a point on the polaroid's paper lands on the card, in design px."""
    return turn_point(x, y, POLAROID_LEFT, POLAROID_TOP, POLAROID_WIDTH, POLAROID_HEIGHT,
                      POLAROID_TILT)


def draw_map_strip(canvas, top, icon, value, caption, fill, outline, rotate):
    """One stat strip of the right-hand column. `icon` is a loaded 52px
    icon, `value` a laid-out Text. Returns its height."""
    dark = rgba(outline)
    label = Text(caption, HAND, 19, line_height=1.1, stroke=4, stroke_color=dark)
    inner = max(52, value.height + label.height)
    height = 10 + inner + 10

    def content(image, draw):
        paste_icon(image, icon, 14, 10 + (inner - 52) / 2)
        text_top = 10 + (inner - value.height - label.height) / 2
        value.draw(draw, 14 + 52 + 12, text_top)
        label.draw(draw, 14 + 52 + 12, text_top + value.height)

    body = strip(MAP_STRIPS_WIDTH, height, rgba(fill), CLIP_STAT, content)
    place(canvas, with_drop_shadow(body, 4), MAP_STRIPS_LEFT, top,
          MAP_STRIPS_WIDTH, height, rotate=rotate)
    return height


def map_tag(text, fill, outline):
    """A small torn tag (the visibility one): padding 6px 20px 3px."""
    label = Text(text, DISPLAY, 22, stroke=6, stroke_color=rgba(outline))
    width, height = 20 + label.width + 20, 6 + label.height + 3
    body = strip(width, height, rgba(fill), CLIP_MEDAL,
                 lambda image, draw: label.draw(draw, 20, 6))
    return body, width, height


def draw_map_strips(canvas, mode, plays, completions, favourites, visibility, featured):
    room = MAP_STRIPS_WIDTH - 14 - 52 - 12 - 18
    top = MAP_STRIPS_TOP

    def count(value, outline):
        return stat_value_text(value, rgba(outline), room, size=34, min_size=30)

    mode_text = drawable_text(mode or "", DISPLAY).upper() or "UNKNOWN"
    mode_value = shrink_to_fit(mode_text, DISPLAY, 32, room, min_size=12,
                               line_height=1, stroke=7, stroke_color=rgba("#5E37B8"))
    strips = (
        (map_icon(MAP_MODE_ICONS.get(mode_text, "party"), 52), mode_value, "game mode",
         "#A57CF7", "#5E37B8", 2),
        (map_icon("play", 52), count(plays, "#3F8F1E"),
         "play" if plays == 1 else "plays", "#8BE04E", "#3F8F1E", -1.5),
        # The profile's "flags reached" flag and colours: a completion is
        # reaching a map's finish.
        (profile_icon("flag", 52), count(completions, "#C23A2E"),
         "completion" if completions == 1 else "completions", "#FF7A6B", "#C23A2E", 1.5),
        (map_icon("star", 52), count(favourites, "#A87A00"),
         "favourite" if favourites == 1 else "favourites", "#FFD64F", "#A87A00", -1),
    )
    for icon, value, caption, fill, outline, rotate in strips:
        top += draw_map_strip(canvas, top, icon, value, caption, fill, outline,
                              rotate) + MAP_STRIPS_GAP

    # Visibility, then Featured beside it (or under it, if they won't fit).
    tags = []
    if visibility:
        tags.append(map_tag(str(visibility).upper(), "#7FE8C2", "#239372") + (-2,))
    if featured:
        tags.append(map_tag("FEATURED", "#FFD64F", "#A87A00") + (2,))
    left = MAP_STRIPS_LEFT
    for body, width, height, rotate in tags:
        if left > MAP_STRIPS_LEFT and left + width > CARD_WIDTH - 20:
            left, top = MAP_STRIPS_LEFT, top + height + 12
        place(canvas, with_drop_shadow(body, 4), left, top, width, height, rotate=rotate)
        left += width + 10


def compose_map_card(*, name, map_id=None, creator_name=None, creator_avatar_png=None,
                     thumbnail_png=None, mode=None, plays=0, favourites=0,
                     visibility=None, featured=False, completions=0, handle_face=None):
    """The map card image and draw_caption's (handle, top-left on the paper).

    With `handle_face` the creator's handle is left off, for the animation.
    """
    plays, favourites = max(0, plays or 0), max(0, favourites or 0)
    completions = max(0, completions or 0)
    shown_name = drawable_text(name or "", DISPLAY)
    if not shown_name:
        shown_name = f"Map {map_id}" if map_id is not None else "Unnamed Map"
    creator = drawable_text(creator_name or "", DISPLAY) or None

    thumbnail = open_image(thumbnail_png)
    colors = dominant_colors(thumbnail) if thumbnail is not None else NO_THUMBNAIL_COLORS
    # Always lightest at the top, darkest at the bottom.
    colors = sorted(colors, key=luma, reverse=True)
    backdrop, footer_outline = map_backdrop(*colors)
    canvas = backdrop.copy()
    handle = draw_polaroid(canvas, shown_name, creator, open_image(creator_avatar_png),
                           thumbnail, handle_face)
    draw_map_strips(canvas, mode, plays, completions, favourites, visibility, featured)
    if map_id is not None:
        draw_footer(canvas, f"map ID {map_id}", "", footer_outline,
                    size=22, inset=48, bottom=22)

    return clip_to(canvas, rounded_mask(CARD_WIDTH, CARD_HEIGHT, 24)), handle


def render_map_card(**fields):
    """A community map's card as PNG bytes.

    `visibility` is Public / Unlisted / Private, or None to leave the tag
    off. The background fades top to bottom between the thumbnail's two
    most common colours; without a thumbnail, between two sky blues.
    Missing avatar or thumbnail bytes get placeholders.
    """
    card, _ = compose_map_card(**fields)
    out = io.BytesIO()
    card.save(out, format="PNG", optimize=False, compress_level=6)
    return out.getvalue()


# ---------------------------------------------------------------- leaderboard card

LEADERBOARD_WIDTH, LEADERBOARD_HEIGHT = 960, 640
# The time medals, best first, so a tier is its index (get_medal_emoji's order).
MEDAL_ICONS = ("medal-diamond", "medal-gold", "medal-silver", "medal-bronze")
PAPER = "#FFF1B5"
TIME_PURPLE = "#3D2490"
NAME_INK = "#2A2F4A"
# rgba(20,20,60,0.2), the lighter shadow under the time pills and sheet flags.
LIGHT_SHADOW = (20, 20, 60, 51)
CLIP_BLOCK = ((0, 3), (25, 0), (50, 2.5), (75, 0), (100, 3), (100, 100), (0, 100))
CLIP_SHEET = ((0, 1), (22, 0), (48, 1.2), (76, 0), (100, 0.8), (99.2, 34), (100, 66),
              (99.4, 99), (72, 100), (44, 98.8), (18, 100), (0, 99.2), (0.8, 64), (0, 30))

# The podium by place (1st, 2nd, 3rd): the block's left, top and width, its
# fill and outline, then the avatar tile's left, top, size, tilt and the
# colour behind the picture. The blocks are 320px tall and run off the card.
PODIUM = (
    (174, 370, 156, "#FFD64F", "#A87A00", (192, 246, 120, 3, "#2A2F4A")),
    (22, 420, 146, "#6CC4F4", "#2A78B8", (43, 312, 104, -4, "#9ED3FF")),
    (336, 450, 146, "#FFA851", "#C4610F", (357, 342, 104, 4, "#C9A6FF")),
)
BLOCK_HEIGHT = 320
# The ranks 4-10 sheet: left 498, top 122, 438 wide, padding 14px 22px 16px,
# rows 46px tall under a 2px dashed rule.
SHEET_LEFT, SHEET_TOP, SHEET_WIDTH, SHEET_PAD = 498, 122, 438, 22
SHEET_ROW = 46
SHEET_ROWS = 7
# The title banner shrinks from 44px to 28px, then loses its tail, to keep
# its right edge here: over the dotted strip, clear of the sheet's column.
TITLE_MAX_RIGHT = 600
# Player names, bigger than the design's 16px (podium) and 17px (sheet).
# Long names shrink to the minimum, then lose their tail.
PODIUM_NAME_SIZE, PODIUM_NAME_MIN = 22, 14
SHEET_NAME_SIZE, SHEET_NAME_MIN = 22, 16


def flag_path(code):
    """The bundled flag for an ISO 3166 alpha-2 code, or None."""
    code = str(code or "").strip().lower()
    if len(code) != 2 or not code.isascii() or not code.isalpha():
        return None
    path = os.path.join(ASSETS, "flags", f"{code}.png")
    return path if os.path.exists(path) else None


@functools.lru_cache(maxsize=128)
def flag_tile(code, width, height):
    """The flag cover-cropped to width x height inside a 2px white border with
    3px corners, or None for a player with no (known) country."""
    path = flag_path(code)
    if path is None:
        return None
    with Image.open(path) as image:
        flag = image.convert("RGBA")
    outer_w, outer_h = width + 4, height + 4
    frame = clip_to(solid(outer_w, outer_h, WHITE), rounded_mask(outer_w, outer_h, 3))
    inner = clip_to(cover_crop(flag, px(width), px(height)), rounded_mask(width, height, 1))
    frame.alpha_composite(inner, (px(2), px(2)))
    return frame


def leaderboard_backdrop(thumbnail):
    """The card's background and the colour its white text is outlined in.

    The map's thumbnail fills it, as a profile card's chosen map does;
    without one, the map card's no-thumbnail sky fade and dots.
    """
    if thumbnail is not None:
        canvas = Image.new("RGBA", (px(LEADERBOARD_WIDTH), px(LEADERBOARD_HEIGHT)))
        return canvas, draw_background(canvas, (11, 11, 20), thumbnail)
    backdrop, outline = map_backdrop(*NO_THUMBNAIL_COLORS, LEADERBOARD_WIDTH,
                                     LEADERBOARD_HEIGHT)
    return backdrop.copy(), outline


def player_name(name, size, min_size, room, **style):
    """A player's name in the card font: shrunk to `min_size` to fit, then cut."""
    text = drawable_text(name or "", DISPLAY) or "Unknown"
    return (fit_text(text, DISPLAY, size, room, min_size=min_size, **style)
            or ellipsize(text, DISPLAY, min_size, room, **style))


def effect_name_text(player, size, min_size, room, style):
    """The name laid out for its username effect: in the effect's font,
    sized like the card font's (fit_name_in_face), or the card font if the
    effect has none or its font can't fit. Drawn later, by AnimatedName."""
    text = drawable_text(player.get("name") or "", DISPLAY) or "Unknown"
    face = player["effect"].get("font") or DISPLAY
    name = None
    if face != DISPLAY:
        name = fit_name_in_face(text, face, room, style, size=size, min_size=min_size)
    return name or player_name(text, size, min_size, room, **style)


def medal_tier(player):
    tier = player.get("tier")
    return tier if isinstance(tier, int) and 0 <= tier < len(MEDAL_ICONS) else None


def draw_title_banner(canvas, title):
    outline = rgba("#5E37B8")
    style = dict(line_height=1, stroke=8, stroke_color=outline, shadow=4)
    room = TITLE_MAX_RIGHT - 24 - (18 + 54 + 12 + 36)
    text = drawable_text(title or "", DISPLAY) or "Leaderboard"
    name = (fit_text(text, DISPLAY, 44, room, min_size=28, **style)
            or ellipsize(text, DISPLAY, 28, room, **style))
    # padding 10px 36px 6px 18px around a 54px trophy and the 44px text with
    # 6px on top; a shrunk title stays centred in the full-size slot.
    inner = 54
    width = 18 + 54 + 12 + name.width + 36
    height = 10 + inner + 6

    def content(image, draw):
        # The banner's own trophy, outlined in its text's purple.
        paste_icon(image, load_icon("leaderboard", "trophy", 54), 18, 10)
        name.draw(draw, 18 + 54 + 12, 10 + (inner - name.height - 6) / 2 + 6)

    body = strip(width, height, rgba("#A57CF7"), CLIP_BANNER, content)
    place(canvas, with_drop_shadow(body, 5), 24, 26, width, height, rotate=-1.5)


def time_pill(time_text, tier):
    """The cream time tag: padding 6px 12px 4px 10px, an optional 34px medal
    with -8px/-2px margins (so it spills out and is clipped), 4px gap."""
    label = shrink_to_fit(time_text, DISPLAY, 18, 112, min_size=12,
                          fill=rgba(TIME_PURPLE))
    inner = max(18 if tier is not None else 0, label.height + 3)
    width = 10 + (30 + 4 if tier is not None else 0) + label.width + 12
    height = 6 + inner + 4

    def content(image, draw):
        x = 10
        if tier is not None:
            place(image, profile_icon(MEDAL_ICONS[tier], 34), x - 2,
                  6 + (inner - 18) / 2 - 8, 34, 34)
            x += 30 + 4
        label.draw(draw, x, 6 + (inner - label.height - 3) / 2 + 3)

    return strip(width, height, rgba(PAPER), CLIP_MEDAL, content), width, height


# The podium's flag: a sticker on the avatar tile's bottom-right corner,
# hanging this far past its right edge, so the name below gets the block's
# whole width. (The design had it beside the name.)
PODIUM_FLAG = (36, 24)
PODIUM_FLAG_OVERHANG = 10
PODIUM_FLAG_TILT = 8


def draw_podium_spot(canvas, index, player, animated=None):
    """One podium place: the avatar tile above (crowned for first, with the
    player's flag on its corner), the block with rank, name and time below.
    `index` is 0 for first.

    With `animated` (a list), a player with an "effect" has their name left
    off and an AnimatedName spec for it appended instead.
    """
    left, top, width, fill, outline, avatar_box = PODIUM[index]
    a_left, a_top, a_size, tilt, empty = avatar_box
    dark = rgba(outline)

    # The crown and flag sit on the tile's corners and tilt with it.
    pad = 40
    side = a_size + 2 * pad
    layer = Image.new("RGBA", (px(side), px(side)), (0, 0, 0, 0))
    # A missing avatar's "?" is outlined in a darker shade of the tile's colour.
    mark_outline = "#%02X%02X%02X" % shade(rgba(empty), 0.6)
    tile = with_drop_shadow(
        framed_avatar(open_image(player.get("avatar_png")), a_size, 6, 22, empty, mark_outline), 6)
    place(layer, tile, pad, pad, a_size, a_size)
    if index == 0:
        place(layer, profile_icon("crown", 56), pad - 22, pad - 30, 56, 56, rotate=-22)
    flag = flag_tile(player.get("country"), *PODIUM_FLAG)
    if flag:
        flag_w, flag_h = PODIUM_FLAG[0] + 4, PODIUM_FLAG[1] + 4
        place(layer, with_drop_shadow(flag, 3), pad + a_size - flag_w + PODIUM_FLAG_OVERHANG,
              pad + a_size - flag_h, flag_w, flag_h, rotate=PODIUM_FLAG_TILT)
    place(canvas, layer, a_left - pad, a_top - pad, side, side, rotate=tilt)

    rank = Text(str(player.get("rank", index + 1)), DISPLAY, 60, line_height=1,
                stroke=10, stroke_color=dark, shadow=5)
    room = width - 16
    style = dict(stroke=5, stroke_color=dark)
    effect = player.get("effect") if animated is not None else None
    if effect:
        name = effect_name_text(player, PODIUM_NAME_SIZE, PODIUM_NAME_MIN, room, style)
    else:
        name = player_name(player.get("name"), PODIUM_NAME_SIZE, PODIUM_NAME_MIN, room, **style)
    row_height = name.height + 3
    pill, pill_width, pill_height = time_pill(player.get("time") or "--", medal_tier(player))
    name_at = []

    def content(image, draw):
        # A column centred under padding 12px 8px 0, 6px apart.
        rank.draw(draw, (width - rank.width) / 2, 12)
        y = 12 + rank.height + 6
        name_at.append(((width - name.width) / 2, y + 3))
        if not effect:
            name.draw(draw, *name_at[0])
        y += row_height + 6
        place(image, with_drop_shadow(pill, 3, color=LIGHT_SHADOW),
              (width - pill_width) / 2, y, pill_width, pill_height)

    body = strip(width, BLOCK_HEIGHT, rgba(fill), CLIP_BLOCK, content)
    place(canvas, with_drop_shadow(body, 6), left, top, width, BLOCK_HEIGHT)
    if effect:
        x, y = name_at[0]
        animated.append(dict(name=name, at=(left + x, top + y), effect=effect, outline=dark,
                             stroke_scale=PODIUM_NAME_SIZE / NAME_SIZE, margin=HANDLE_MARGIN))


def dashed_rule(draw, left, right, y, color, dash=6, gap=4):
    """A 2px dashed border-top."""
    x = left
    while x < right:
        end = min(x + dash, right)
        draw.rectangle((px(x), px(y), px(end) - 1, px(y + 2) - 1), fill=color)
        x += dash + gap


def draw_sheet_row(image, draw, player, top, animated=None):
    """One row of the sheet: rank, flag, name, medal, time, 10px apart.
    `animated` as for draw_podium_spot, but with the name's top-left on
    the sheet: the caller knows how the sheet turns."""
    left, right = SHEET_PAD, SHEET_WIDTH - SHEET_PAD
    middle = top + SHEET_ROW / 2

    def centred(text):
        # Luckiest Guy rows carry 3px of padding on top.
        return middle - (text.height + 3) / 2 + 3

    rank = shrink_to_fit(f"#{player.get('rank', '')}", DISPLAY, 20, 38 + 6, min_size=14,
                         fill=rgba(MAP_PURPLE))
    rank.draw(draw, left, centred(rank))
    x = left + 38 + 10

    time = shrink_to_fit(player.get("time") or "--", DISPLAY, 19, 94, min_size=12,
                         fill=rgba(TIME_PURPLE))
    time.draw(draw, right - time.width, centred(time))
    name_right = right - 94 - 10

    tier = medal_tier(player)
    if tier is not None:
        place(image, profile_icon(MEDAL_ICONS[tier], 34), name_right - 34, middle - 17, 34, 34)
        name_right -= 34 + 10

    flag = flag_tile(player.get("country"), 30, 20)
    if flag:
        place(image, with_drop_shadow(flag, 2, color=LIGHT_SHADOW), x, middle - 12, 34, 24)
        x += 34 + 10

    effect = player.get("effect") if animated is not None else None
    if effect:
        # The plain name is dark ink with no outline, which an effect's
        # white base would lose on the cream paper: give it an ink outline,
        # as the map card's handle has.
        ink = rgba(NAME_INK)
        name = effect_name_text(player, SHEET_NAME_SIZE, SHEET_NAME_MIN, name_right - x,
                                dict(stroke=4, stroke_color=ink))
        animated.append(dict(name=name, at=(x, centred(name)), effect=effect, outline=ink,
                             stroke_scale=SHEET_NAME_SIZE / NAME_SIZE, margin=SHEET_NAME_MARGIN))
        return
    name = player_name(player.get("name"), SHEET_NAME_SIZE, SHEET_NAME_MIN, name_right - x,
                       fill=rgba(NAME_INK))
    name.draw(draw, x, centred(name))


# Room round an animated sheet name: small enough that neighbouring rows'
# patches (48px apart) never overlap, since each is pasted over the frame.
SHEET_NAME_MARGIN = 8


def draw_sheet(canvas, title, players, empty_note, animated=None):
    """The cream sheet of ranks 4-10, its height following its rows. With no
    rows it shows `empty_note` in a row of its own. `animated` as for
    draw_podium_spot."""
    purple = rgba(MAP_PURPLE)
    rule = rgba("#E9D27E")
    heading = shrink_to_fit(title or "", HAND, 26, SHEET_WIDTH - 2 * SHEET_PAD, min_size=16,
                            line_height=1, fill=purple)
    rows = max(1, len(players))
    height = 14 + 26 + 6 + rows * (2 + SHEET_ROW) + 16
    on_sheet = [] if animated is not None else None

    def content(image, draw):
        heading.draw(draw, (SHEET_WIDTH - heading.width) / 2, 14 + (26 - heading.height) / 2)
        y = 14 + 26 + 6
        for player in players:
            dashed_rule(draw, SHEET_PAD, SHEET_WIDTH - SHEET_PAD, y, rule)
            draw_sheet_row(image, draw, player, y + 2, on_sheet)
            y += 2 + SHEET_ROW
        if not players:
            dashed_rule(draw, SHEET_PAD, SHEET_WIDTH - SHEET_PAD, y, rule)
            note = Text(empty_note, HAND, 24, fill=purple)
            note.draw(draw, (SHEET_WIDTH - note.width) / 2, y + 2 + (SHEET_ROW - note.height) / 2)

    body = strip(SHEET_WIDTH, height, rgba(PAPER), CLIP_SHEET, content)
    place(canvas, with_drop_shadow(body, 6), SHEET_LEFT, SHEET_TOP, SHEET_WIDTH, height,
          rotate=SHEET_TILT)
    for spec in on_sheet or ():
        spec.update(rotate=SHEET_TILT, to_canvas=lambda x, y: turn_point(
            x, y, SHEET_LEFT, SHEET_TOP, SHEET_WIDTH, height, SHEET_TILT))
        animated.append(spec)


SHEET_TILT = 1.2


def compose_leaderboard_card(*, title, subtitle="", sheet_title="", footer="", players=(),
                             thumbnail_png=None, animate=False):
    """The card as an RGBA image, and with `animate` the AnimatedName specs
    for every player with an "effect" (whose names are left off)."""
    players = list(players)[:3 + SHEET_ROWS]
    animated = [] if animate else None
    canvas, text_outline = leaderboard_backdrop(open_image(thumbnail_png))
    draw_title_banner(canvas, title)
    if subtitle:
        text = shrink_to_fit(subtitle, HAND, 26, SHEET_LEFT - 40 - 10, min_size=16)
        draw_glowing_text(canvas, [(text, 40, 112)], text_outline)

    # Second, first, third: each avatar overlaps the block to its left.
    for index in (1, 0, 2):
        if index < len(players):
            draw_podium_spot(canvas, index, players[index], animated)
    draw_sheet(canvas, sheet_title, players[3:],
               "no times yet" if not players else "nobody else yet", animated)

    if footer:
        text = shrink_to_fit(footer, HAND, 21, LEADERBOARD_WIDTH - SHEET_LEFT, min_size=14)
        draw_glowing_text(canvas, [(text, LEADERBOARD_WIDTH - 40 - text.width,
                                    LEADERBOARD_HEIGHT - 20 - text.height)], text_outline)

    card = clip_to(canvas, rounded_mask(LEADERBOARD_WIDTH, LEADERBOARD_HEIGHT, 24))
    return card, animated or []


def render_leaderboard_card_animated(**fields):
    """The leaderboard with every player's username effect playing on their
    name, as animated WebP bytes. Each player is a dict as for
    render_leaderboard_card, plus "effect" (a username_effects effect) for
    those who have one. All the effects share one loop.

    Half size, like the other animated cards: names spread over the whole
    card make every frame's changed area most of it, and libwebp takes ~4x
    as long to encode one at full size, for a picture Discord shows at
    about 600px wide anyway. Frames are drawn as the encoder takes them
    (encode_lazy_animation), so only one is held.
    """
    with ANIMATION_LOCK:
        card, specs = compose_leaderboard_card(animate=True, **fields)
        frames_count, delay, cycles = plan_shared_loop([spec["effect"] for spec in specs])
        names = [
            AnimatedName(card, spec["name"], spec["at"], spec["effect"], spec_cycles,
                         outline=spec["outline"], stroke_scale=spec["stroke_scale"],
                         to_canvas=spec.get("to_canvas", lambda x, y: (x, y)),
                         rotate=spec.get("rotate", 0), margin=spec["margin"],
                         keep_outline=True)
            for spec, spec_cycles in zip(specs, cycles)
        ]
        still = card.resize((card.width // 2, card.height // 2), Image.LANCZOS)
        del card

        def draw_frame(index, image):
            # Each patch covers its whole region, so the last frame's names
            # are simply drawn over.
            for name in names:
                image.paste(name.patch(index / frames_count), name.at)

        return encode_lazy_animation(still, frames_count, draw_frame, delay)


def render_leaderboard_card(**fields):
    """A map or Daily Cup leaderboard as PNG bytes.

    `players` is the board's top entries in the order to show them (ties
    keep it), each a dict: rank, name, time (already formatted), and
    optionally country (ISO alpha-2), tier (0 diamond .. 3 bronze, or None
    for no medal) and avatar_png (used for the top 3). The first three
    stand on the podium; the next seven go on the sheet, which says so
    when there's nobody past third. `thumbnail_png` (the map's, or the
    cup map's) fills the background; without it, the map card's sky fade.
    Username effects are ignored here; see render_leaderboard_card_animated.
    """
    card, _ = compose_leaderboard_card(**fields)
    out = io.BytesIO()
    card.save(out, format="PNG", optimize=False, compress_level=6)
    return out.getvalue()


# ---------------------------------------------------------------- animated name

# One animated render at a time: its frames are held in memory until the
# encoder has them all, and the VPS caps the bot at 400 MB.
ANIMATION_LOCK = threading.Lock()
# Frame counts and per-frame delays tried when fitting a seamless loop.
LOOP_FRAMES = range(20, 49)
LOOP_DELAYS_MS = (50, 60, 70, 80, 90, 100)
# A motion that would turn less than this many times even in the longest
# loop is held still: rounding it up to a whole turn would at least double
# its speed, which looks further from the game than not moving.
MIN_LOOP_CYCLES = 0.6
# Effect gradients are smooth, so they're computed at this fraction of the
# card's resolution and scaled up.
GRADIENT_RESOLUTION = 0.5
# Sequence lookup-table size.
GRADIENT_SAMPLES = 512
# Animated WebP quality; the card is flat colour, so it compresses well.
WEBP_QUALITY = 88
# libwebp's speed/size trade-off, 0-6. 2 is as sharp as 4 here at ~60% of
# the time; the file is a few percent bigger.
WEBP_METHOD = 2


def _sequence_table(stops, kind):
    """GRADIENT_SAMPLES values of a keypoint sequence, wrapping like ezVisualz.

    ezVisualz scrolls a gradient by moving every keypoint along and wrapping
    it round, so the sequence behaves as if it repeats: past the last
    keypoint it carries on from the first one again.
    """
    points = sorted(stops)
    extended = ([(points[-1][0] - 1, points[-1][1])] + points
                + [(points[0][0] + 1, points[0][1])])
    table = []
    for i in range(GRADIENT_SAMPLES):
        u = i / GRADIENT_SAMPLES
        for (t0, v0), (t1, v1) in zip(extended, extended[1:]):
            if t0 <= u < t1:
                f = (u - t0) / (t1 - t0)
                if kind == "color":
                    table.append(bytes(round(a + (b - a) * f) for a, b in zip(v0, v1)))
                else:
                    # Transparency 0-1 -> opacity 255-0.
                    table.append(bytes((round((1 - (v0 + (v1 - v0) * f)) * 255),)))
                break
    return table


def _gradient_image(table, mode, angle, offset, box, size):
    """A UIGradient-like fill for a `size` image: colours from `table`, along
    `angle` (degrees clockwise), scrolled by `offset`, spanning `box`.

    Like a UIGradient it spans the label's box, not the image, so a stroke
    spilling outside the box gets the end colours.
    """
    k = GRADIENT_RESOLUTION
    width, height = max(1, round(size[0] * k)), max(1, round(size[1] * k))
    bx0, by0, bx1, by1 = (v * k for v in box)
    cx, cy = (bx0 + bx1) / 2, (by0 + by1) / 2
    theta = math.radians(angle)
    # Half the box's extent along the gradient's direction.
    reach = max(1.0, (bx1 - bx0) / 2 * abs(math.cos(theta))
                + (by1 - by0) / 2 * abs(math.sin(theta)))
    samples = len(table)
    if angle % 360 == 0:
        # Not tilted: one row across the image, no rotation needed.
        row = bytearray()
        for x in range(width):
            t = min(1.0, max(0.0, (x + 0.5 - cx + reach) / (2 * reach)))
            row += table[int(((t - offset) % 1.0) * samples) % samples]
        line = Image.frombytes(mode, (width, 1), bytes(row))
        return line.resize(size, Image.BILINEAR)

    far = max(math.hypot(x - cx, y - cy) for x in (0, width) for y in (0, height))
    side = int(far * 2) + 4

    row = bytearray()
    for x in range(side):
        t = min(1.0, max(0.0, (x + 0.5 - side / 2 + reach) / (2 * reach)))
        row += table[int(((t - offset) % 1.0) * samples) % samples]
    line = Image.frombytes(mode, (side, 1), bytes(row))
    square = line.resize((side, side), Image.NEAREST).rotate(-angle, resample=Image.BILINEAR)
    left, top = round(side / 2 - cx), round(side / 2 - cy)
    crop = square.crop((left, top, left + width, top + height))
    return crop.resize(size, Image.BILINEAR)


def _loop_rates(effect):
    """Every repeating motion in the effect, as (key, cycles per second)."""
    rates = []
    for part in ("fill", "stroke"):
        layer = effect.get(part)
        if not layer:
            continue
        rates.append(((part, "speed"), layer["speed"]))
        if layer["transparency"]:
            rates.append(((part, "transparency_speed"), layer["transparency_speed"]))
        angle = layer["angle"]
        if isinstance(angle, tuple) and angle[0] == "spin":
            rates.append(((part, "spin"), angle[2] / 360))
        elif isinstance(angle, tuple) and angle[0] == "wobble":
            rates.append(((part, "wobble"), angle[3] / (2 * math.pi)))
    if effect.get("pulse"):
        rates.append((("pulse", "pulse"), effect["pulse"][2] / (2 * math.pi)))
    return [(key, rate) for key, rate in rates if rate]


def plan_loop(effect):
    """Frames, delay (ms) and whole-cycle counts per motion for a seamless loop.

    Each motion is rounded to a whole number of cycles over the loop (or
    held still if it would barely move), picking the frame count and delay
    that change the effect's speeds the least.
    """
    return _plan_rates(_loop_rates(effect))


def plan_shared_loop(effects):
    """plan_loop for several effects playing in one picture: one frame count
    and delay for all, and each effect's own cycle counts, in order."""
    rates = [((index,) + key, rate)
             for index, effect in enumerate(effects) for key, rate in _loop_rates(effect)]
    frames, delay, cycles = _plan_rates(rates)
    per_effect = [{} for _ in effects]
    for (index, *key), count in cycles.items():
        per_effect[index][tuple(key)] = count
    return frames, delay, per_effect


def _plan_rates(rates):
    # A motion that can't get far even in the longest loop is held still;
    # every other one has to move, whatever loop length is picked.
    longest = max(LOOP_FRAMES) * max(LOOP_DELAYS_MS) / 1000
    moving = {key for key, rate in rates if abs(rate) * longest >= MIN_LOOP_CYCLES}
    best = None
    for delay in LOOP_DELAYS_MS:
        for frames in LOOP_FRAMES:
            duration = frames * delay / 1000
            # Fewer frames save memory, but long delays look choppy; the
            # latter matters more.
            cost, cycles = frames * 0.001 + (delay - 50) * 0.002, {}
            for key, rate in rates:
                if key not in moving:
                    cycles[key] = 0
                    continue
                actual = abs(rate) * duration
                whole = max(1, round(actual))
                cost += abs(whole - actual) / actual
                cycles[key] = whole if rate > 0 else -whole
            if best is None or cost < best[0]:
                best = (cost, frames, delay, cycles)
    _, frames, delay, cycles = best
    return frames, delay, cycles


def _layer_state(layer, part, cycles, phase):
    """Angle, colour offset and transparency offset at loop position `phase` (0-1)."""
    angle = layer["angle"]
    if isinstance(angle, tuple) and angle[0] == "spin":
        angle = angle[1] + 360 * cycles.get((part, "spin"), 0) * phase
    elif isinstance(angle, tuple) and angle[0] == "wobble":
        _, centre, amplitude, _ = angle
        angle = centre + amplitude * math.sin(
            2 * math.pi * cycles.get((part, "wobble"), 0) * phase)
    offset = layer["offset"] + cycles.get((part, "speed"), 0) * phase
    transparency_offset = cycles.get((part, "transparency_speed"), 0) * phase
    return angle, offset, transparency_offset


def _stroke_factor(effect, cycles, phase):
    """The card outline's width multiplier for a pulsing stroke.

    ezVisualz pulses a thin in-game stroke by up to 3x; the card's outline
    is already chunky, so the swing is toned down to stay readable.
    """
    pulse = effect.get("pulse")
    if not pulse:
        return 1.0
    low, high, _ = pulse
    wave = (math.sin(2 * math.pi * cycles.get(("pulse", "pulse"), 0) * phase) + 1) / 2
    multiplier = low + (high - low) * wave
    return min(1.8, max(0.6, 1 + (multiplier - 1) * 0.35))


class NameAnimator:
    """Draws the name banner's text for one frame of a username effect.

    `stroke_scale` thins the effect's own outline for a smaller name than
    the profile's (the map card's creator handle). `keep_outline` keeps the
    card's own outline at full width under an effect's thinner one, so a
    small name still reads when the effect's colours are close to what's
    behind it (gold on the orange podium block).
    """

    def __init__(self, banner, effect, cycles, stroke_scale=1.0, keep_outline=False):
        self.effect = effect
        self.cycles = cycles
        name = banner["name"]
        self.name = name
        x0, y0, x1, y1 = banner["box"]
        self.size = (x1 - x0, y1 - y0)
        self.clip = banner["mask"]
        tx, ty = banner["text_at"]
        self.origin = (px(tx + name.x_offset), px(ty + name.baseline))
        self.stroke_width = round(name.stroke * SCALE / 2)
        # An effect's own outline is as thick as the game makes it (its UIStroke
        # Thickness, in pixels) -- the card's chunky outline would fill in the
        # fine detail of faces like Faster One or Monoton.
        if effect.get("stroke") and effect.get("size"):
            self.stroke_width = max(1, round(effect["size"] * SCALE * stroke_scale))
        # The label's box, which the gradients span.
        self.text_box = (px(tx), px(ty), px(tx + name.width), px(ty + name.height))
        outline = banner["outline"]

        outline_width = self.stroke_width
        if keep_outline:
            # The effect's stroke takes the inner half of the card's outline
            # at most, so a ring of the dark outline always shows outside it.
            outline_width = max(outline_width, round(name.stroke * SCALE / 2))
            self.stroke_width = max(1, min(self.stroke_width, outline_width // 2))
        self.fill_mask = self._mask(0)
        self.full_mask = self._mask(self.stroke_width)
        outline_mask = (self.full_mask if outline_width == self.stroke_width
                        else self._mask(outline_width))
        # Under every effect: the card's own shadow and purple outline, so
        # transparent parts of an effect fall back to the normal look.
        base = Image.new("RGBA", self.size, (0, 0, 0, 0))
        base.paste(outline, (0, 0), self._mask(outline_width, dy=px(name.shadow)))
        base.paste(outline, (0, 0), outline_mask)
        if not effect.get("fill"):
            base.paste(WHITE, (0, 0), self.fill_mask)
        self.base = base

        self.tables = {}
        for part in ("fill", "stroke"):
            layer = effect.get(part)
            if layer:
                self.tables[part] = (
                    _sequence_table(layer["colors"], "color"),
                    _sequence_table(layer["transparency"], "alpha")
                    if layer["transparency"] else None,
                )

    def _mask(self, stroke_width, dy=0):
        mask = Image.new("L", self.size, 0)
        ImageDraw.Draw(mask).text(
            (self.origin[0], self.origin[1] + dy), self.name.text, font=self.name.font,
            fill=255, anchor="ls", stroke_width=stroke_width, stroke_fill=255,
        )
        return mask

    def _paint(self, image, part, mask, phase):
        layer = self.effect[part]
        colors, alphas = self.tables[part]
        angle, offset, transparency_offset = _layer_state(layer, part, self.cycles, phase)
        color = _gradient_image(colors, "RGB", angle, offset, self.text_box, self.size)
        if alphas is not None:
            mask = ImageChops.multiply(mask, _gradient_image(
                alphas, "L", angle, transparency_offset, self.text_box, self.size))
        image.paste(color, (0, 0), mask)

    def frame(self, phase):
        """The text layer (banner-sized, clipped to the strip) at `phase` 0-1."""
        image = self.base.copy()
        if self.effect.get("stroke"):
            factor = _stroke_factor(self.effect, self.cycles, phase)
            width = max(1, round(self.stroke_width * factor))
            mask = self.full_mask if width == self.stroke_width else self._mask(width)
            self._paint(image, "stroke", mask, phase)
            if not self.effect.get("fill"):
                image.paste(WHITE, (0, 0), self.fill_mask)
        if self.effect.get("fill"):
            self._paint(image, "fill", self.fill_mask, phase)
        return clip_to(image, self.clip)


def _even_box(box, size):
    """Grow a box to even coordinates, so it halves exactly."""
    x0, y0, x1, y1 = box
    x0, y0 = x0 - x0 % 2, y0 - y0 % 2
    x1, y1 = min(size[0], x1 + x1 % 2), min(size[1], y1 + y1 % 2)
    return x0, y0, x1, y1


def render_profile_card_animated(effect, **fields):
    """The card with the username effect playing, as animated WebP bytes.

    WebP rather than GIF: it keeps the full colour of the gradients and the
    soft rounded corners, where GIF has 256 colours and on/off transparency.
    Rendered at half the PNG's resolution, since every frame is held in
    memory until encoded. Only the name banner changes between frames, so
    it's the only part redrawn.
    """
    with ANIMATION_LOCK:
        # The name plays in the font the game gives the effect.
        below, above, banner = compose_profile_card(
            with_name=False, name_face=effect.get("font") or DISPLAY, **fields)
        frames_count, delay, cycles = plan_loop(effect)
        animator = NameAnimator(banner, effect, cycles)

        full_size = below.size
        half_size = (full_size[0] // 2, full_size[1] // 2)
        region = _even_box(banner["box"], full_size)
        bx0, by0 = banner["box"][:2]
        below_region, above_region = below.crop(region), above.crop(region)
        still = below.copy()
        still.alpha_composite(above)
        still = still.resize(half_size, Image.LANCZOS)
        del below, above

        at = (region[0] // 2, region[1] // 2)
        patch_size = ((region[2] - region[0]) // 2, (region[3] - region[1]) // 2)
        frames = []
        for index in range(frames_count):
            patch = below_region.copy()
            patch.alpha_composite(animator.frame(index / frames_count),
                                  (bx0 - region[0], by0 - region[1]))
            patch.alpha_composite(above_region)
            frame = still.copy()
            frame.paste(patch.resize(patch_size, Image.LANCZOS), at)
            frames.append(frame)

        out = io.BytesIO()
        frames[0].save(out, format="WEBP", save_all=True, append_images=frames[1:],
                       duration=delay, loop=0, quality=WEBP_QUALITY, method=WEBP_METHOD,
                       # No periodic keyframes: only the name changes, so
                       # every frame after the first stores just that patch.
                       # The defaults re-encode the whole card every few
                       # frames -- 6x slower and 3-4x bigger, for nothing.
                       kmin=0, kmax=0)
        return out.getvalue()


# Room around the creator's handle for its outline, shadow and any flourish
# of an effect's font, in design px.
HANDLE_MARGIN = 14


class AnimatedName:
    """A name playing its username effect on a still card, one small patch
    per frame.

    The name is drawn upright on a patch with `margin` design px of room
    round it, turned with whatever it sits on (`rotate` degrees about
    `to_canvas`'s box) and laid over the card's own pixels there. `at` is
    the name box's top-left in that box's coordinates; `to_canvas` maps a
    point of the box to the card.
    """

    def __init__(self, card, name, at, effect, cycles, *, outline, stroke_scale,
                 to_canvas=lambda x, y: (x, y), rotate=0, margin=HANDLE_MARGIN,
                 keep_outline=False, shrink=2):
        """`shrink` is how much smaller than the card the frames are (2 for
        the half-size animations, 1 for full size)."""
        size = (px(name.width + 2 * margin), px(name.height + 2 * margin))
        size = (size[0] + size[0] % 2, size[1] + size[1] % 2)
        self.animator = NameAnimator({
            "name": name,
            "box": (0, 0) + size,
            "mask": Image.new("L", size, 255),
            "text_at": (margin, margin),
            "outline": outline,
        }, effect, cycles, stroke_scale=stroke_scale, keep_outline=keep_outline)
        self.rotate = rotate
        self.shrink = shrink

        # Where the patch's centre lands once its box has turned.
        x, y = at
        centre = to_canvas(x - margin + size[0] / SCALE / 2, y - margin + size[1] / SCALE / 2)
        turned = Image.new("L", size).rotate(-rotate, expand=True).size if rotate else size
        left = px(centre[0]) - turned[0] // 2
        top = px(centre[1]) - turned[1] // 2
        region = _even_box((left, top, left + turned[0], top + turned[1]), card.size)
        self.card_region = card.crop(region)
        self.offset = (left - region[0], top - region[1])
        # Where the (shrunk) patch goes on the (shrunk) frame.
        self.at = (region[0] // shrink, region[1] // shrink)
        self.patch_size = ((region[2] - region[0]) // shrink, (region[3] - region[1]) // shrink)

    def patch(self, phase):
        layer = self.animator.frame(phase)
        if self.rotate:
            layer = layer.rotate(-self.rotate, resample=Image.BICUBIC, expand=True)
        patch = self.card_region.copy()
        patch.alpha_composite(layer, self.offset)
        if self.shrink == 1:
            return patch
        return patch.resize(self.patch_size, Image.LANCZOS)


def encode_lazy_animation(first, count, draw_frame, delay):
    """Animated WebP bytes from `count` frames drawn as the encoder asks for
    them, so only one is ever held: `draw_frame(index, image)` paints frame
    `index` over `image`, which starts as `first` (and keeps the previous
    frame's pixels).

    Pillow's WebP writer walks a multi-frame image with seek(); a plain
    image given n_frames and a seek() that redraws it in place passes for
    one, without touching Pillow's internals.
    """
    image = first.copy()

    def seek(index):
        draw_frame(index, image)

    image.n_frames = count
    image.seek = seek
    out = io.BytesIO()
    image.save(out, format="WEBP", save_all=True, duration=delay, loop=0,
               quality=WEBP_QUALITY, method=WEBP_METHOD,
               kmin=0, kmax=0)  # see render_profile_card_animated
    return out.getvalue()


def encode_name_animation(card, names, frames_count, delay):
    """The card at half size with each AnimatedName playing, as WebP bytes.
    The names' patches must not overlap: each is pasted over the frame."""
    still = card.resize((card.width // 2, card.height // 2), Image.LANCZOS)
    frames = []
    for index in range(frames_count):
        frame = still.copy()
        for name in names:
            frame.paste(name.patch(index / frames_count), name.at)
        frames.append(frame)
    out = io.BytesIO()
    frames[0].save(out, format="WEBP", save_all=True, append_images=frames[1:],
                   duration=delay, loop=0, quality=WEBP_QUALITY, method=WEBP_METHOD,
                   kmin=0, kmax=0)  # see render_profile_card_animated
    return out.getvalue()


def render_map_card_animated(effect, **fields):
    """The map card with the creator's username effect playing on their
    handle, as animated WebP bytes (half resolution, like the profile's).

    The handle sits on the tilted polaroid, so each frame draws it upright
    on a small patch, turns the patch with the paper and lays it on the
    still card; nothing else on the card changes.
    """
    with ANIMATION_LOCK:
        card, (handle, at) = compose_map_card(
            handle_face=effect.get("font") or DISPLAY, **fields)
        frames_count, delay, cycles = plan_loop(effect)
        name = AnimatedName(card, handle, at, effect, cycles, outline=rgba(MAP_PURPLE),
                            stroke_scale=CREATOR_HANDLE_SIZE / NAME_SIZE,
                            to_canvas=paper_to_canvas, rotate=POLAROID_TILT)
        return encode_name_animation(card, [name], frames_count, delay)


# ---------------------------------------------------------------- badges card

BADGES_WIDTH, BADGES_HEIGHT = 960, 640
# 8 columns x 3 rows; the grid is 900px wide at (30, 170), gaps 12px 10px.
BADGE_COLUMNS, BADGE_ROWS = 8, 3
BADGES_PER_PAGE = BADGE_COLUMNS * BADGE_ROWS
BADGE_GRID_LEFT, BADGE_GRID_TOP, BADGE_GRID_WIDTH = 30, 170, 900
BADGE_GAP_X, BADGE_GAP_Y = 10, 12
BADGE_CELL = (BADGE_GRID_WIDTH - BADGE_GAP_X * (BADGE_COLUMNS - 1)) / BADGE_COLUMNS
BADGE_TILE = 88
BADGE_NAME_SIZE, BADGE_NAME_MIN, BADGE_NAME_LINE = 16, 12, 1.05
# Outline colours handed out in turn, in the design's column order.
BADGE_COLORS = ("#A57CF7", "#6CC4F4", "#FFA851", "#8BE04E",
                "#FF7A6B", "#7FE8C2", "#FFD64F", "#6F7FE8")
CLIP_BAR = ((1.5, 0), (98.5, 0), (100, 25), (98.8, 50), (100, 75), (98.5, 100),
            (1.5, 100), (0, 75), (1.2, 50), (0, 25))
CLIP_BAR_FILL = ((0, 0), (97, 0), (100, 25), (97.5, 50), (100, 75), (97, 100), (0, 100))
# The name banner keeps clear of the progress column (right 30, 300 wide).
BADGES_BANNER_MAX_RIGHT = 620


@functools.lru_cache(maxsize=16)
def badge_outline(shape, dashed, color, size=BADGE_TILE):
    """The design's outline frame (white, with a see-through shade under
    it) tinted `color`, as its CSS mask + background does."""
    name = f"outline-{shape}{'-dashed' if dashed else ''}"
    with Image.open(os.path.join(ASSETS, "badges", f"{name}.png")) as image:
        alpha = image.convert("RGBA").getchannel("A").resize(
            (px(size), px(size)), Image.LANCZOS)
    tinted = Image.new("RGBA", alpha.size, color[:3] + (0,))
    tinted.putalpha(alpha.point(lambda a: a * color[3] // 255))
    return tinted


def badge_icon(icon, size, circle, locked):
    """The item's art cover-cropped to `size`, cut round or to 3px corners.
    Locked: grayscale(1) brightness(1.25) at half opacity."""
    art = cover_crop(icon, px(size), px(size))
    if locked:
        grey = art.convert("L").point(lambda v: min(255, round(v * 1.25)))
        alpha = art.getchannel("A").point(lambda a: a // 2)
        art = Image.merge("RGBA", (grey, grey, grey, alpha))
    return clip_to(art, rounded_mask(size, size, size / 2 if circle else 3))


def badge_placeholder(size, circle, color, locked):
    """A missing icon: the outline colour, deepened, with a question mark;
    pale and see-through when locked."""
    if locked:
        fill, mark_fill, mark_outline = (200, 214, 232, 128), (255, 255, 255, 140), rgba("#4F78B0", 140)
    else:
        fill, mark_fill, mark_outline = shade(color, 0.6) + (255,), WHITE, shade(color, 0.35) + (255,)
    tile = solid(size, size, fill)
    mark = Text("?", DISPLAY, round(size / 2), line_height=1, stroke=size / 12,
                stroke_color=mark_outline, fill=mark_fill)
    mark.draw(ImageDraw.Draw(tile), (size - mark.width) / 2, (size - mark.height) / 2 + size / 36)
    return clip_to(tile, rounded_mask(size, size, size / 2 if circle else 3))


def _cut(text, font, room):
    """The text with its tail swapped for an ellipsis until it fits."""
    if font.getlength(text) / SCALE <= room:
        return text
    while text and font.getlength(text + "…") / SCALE > room:
        text = text[:-1]
    return text.rstrip() + "…"


@functools.lru_cache(maxsize=512)
def wrap_badge_name(name, room=BADGE_CELL):
    """The name as (lines, size): at most two lines wrapped at spaces, as
    the browser would. A word too wide for the column shrinks the whole
    name (down to 12px); a name still over two lines at 14px is cut short
    on its second."""
    words = drawable_text(name or "", HAND).split() or ["?"]
    lines, size = None, BADGE_NAME_MIN
    for size in range(BADGE_NAME_SIZE, BADGE_NAME_MIN - 1, -1):
        font = load_font(HAND, size)
        if max(font.getlength(word) for word in words) / SCALE > room:
            continue
        lines, current = [], words[0]
        for word in words[1:]:
            if font.getlength(f"{current} {word}") / SCALE <= room:
                current = f"{current} {word}"
            else:
                lines.append(current)
                current = word
        lines.append(current)
        if len(lines) <= 2 or size <= 14:
            break
    font = load_font(HAND, size)
    if lines is None:
        # One word too long even at the smallest size.
        lines = [" ".join(words)]
    if len(lines) > 2:
        lines = [lines[0], " ".join(lines[1:])]
    return tuple(_cut(line, font, room) for line in lines), size


def draw_badge_item(canvas, item, left, top):
    """One grid cell `BADGE_CELL` wide at (left, top): the outlined icon,
    its name centred 4px under it."""
    earned = bool(item.get("earned"))
    circle = bool(item.get("circle"))
    color = rgba(item.get("color") or BADGE_COLORS[0])
    tile_left = left + (BADGE_CELL - BADGE_TILE) / 2
    # Always white: solid when earned, dashed when locked.
    outline = badge_outline("circle" if circle else "rect", not earned, WHITE)
    canvas.alpha_composite(outline, (px(tile_left), px(top)))
    # Earned or not, the icon covers the ring's inner half.
    size, inset = 72, 8
    icon = open_image(item.get("icon_png"))
    if icon is None and not circle:
        icon = map_placeholder(size)
    art = (badge_icon(icon, size, circle, not earned) if icon is not None
           else badge_placeholder(size, circle, color, not earned))
    canvas.alpha_composite(art, (px(tile_left + inset), px(top + inset)))

    lines, size = wrap_badge_name(item.get("name") or "")
    style = (dict(fill=WHITE, stroke=4, stroke_color=rgba("#3D2490")) if earned else
             dict(fill=rgba("#EAF4FF"), stroke=4, stroke_color=rgba("#4F78B0")))
    texts = [Text(line, HAND, size, line_height=BADGE_NAME_LINE, **style) for line in lines]
    # On a layer of their own, so a locked name fades as a whole (opacity .85)
    # rather than its fill showing the outline through.
    pad = 8
    layer = Image.new("RGBA", (px(BADGE_CELL + 2 * pad),
                               px(sum(t.height for t in texts) + 2 * pad)), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    y = pad
    for text in texts:
        text.draw(draw, pad + (BADGE_CELL - text.width) / 2, y)
        y += text.height
    if not earned:
        layer.putalpha(layer.getchannel("A").point(lambda a: a * 85 // 100))
    canvas.alpha_composite(layer, (px(left - pad), px(top + BADGE_TILE + 4 - pad)))


def badge_row_height(items):
    """The 88px tile, a 4px gap, then the tallest name: rows size as a CSS
    grid's do, to their tallest cell."""
    lines = max((len(wrap_badge_name(item.get("name") or "")[0]) for item in items),
                default=1)
    return BADGE_TILE + 4 + lines * BADGE_NAME_SIZE * BADGE_NAME_LINE


def draw_badge_grid(canvas, items):
    top = BADGE_GRID_TOP
    for start in range(0, len(items), BADGE_COLUMNS):
        row = items[start:start + BADGE_COLUMNS]
        for column, item in enumerate(row):
            draw_badge_item(canvas, item,
                            BADGE_GRID_LEFT + column * (BADGE_CELL + BADGE_GAP_X), top)
        top += badge_row_height(row) + BADGE_GAP_Y


def player_backdrop(username, avatar, background, width, height):
    """The profile card's background at any size: the player's chosen map
    thumbnail; else their avatar's two main colours, lightest at the top,
    under the dots; else their chat colour. Returns (canvas, the colour
    white text over it is outlined in)."""
    if background is None and avatar is not None:
        colors = sorted(dominant_colors(avatar), key=luma, reverse=True)
        backdrop, outline = map_backdrop(*colors, width, height)
        return backdrop.copy(), outline
    canvas = Image.new("RGBA", (px(width), px(height)), (0, 0, 0, 0))
    return canvas, draw_background(canvas, roblox_name_color(username), background)


@functools.lru_cache(maxsize=4)
def map_placeholder(size):
    """A map with no thumbnail, as the map card shows it: the dotted sky
    fade with the blue map icon in the middle, `size` px square."""
    image = map_backdrop(*NO_THUMBNAIL_PHOTO_COLORS, size, size)[0].copy()
    icon = round(size * 0.6)
    paste_icon(image, map_icon("map-blue", icon), (size - icon) / 2, (size - icon) / 2)
    return image


def draw_badges_header(canvas, username, avatar, text_outline, *,
                       subtitle="Badges & Achievements", max_right=BADGES_BANNER_MAX_RIGHT,
                       empty="#2A2F4A", mark_outline="#454D73", avatar_on_top=False,
                       with_name=True, face=DISPLAY):
    """The avatar tile, the purple name banner over its edge, the subtitle.
    Shared by the badges and medals cards, whose headers are the same.

    `avatar_on_top` lays the tile over the banner's end, as the profile
    card does. `face` sets the name in a username effect's font; without
    `with_name` the banner is left empty for an animation to fill.
    Returns (name Text, its top-left in the banner, banner-to-card mapper).
    """
    def draw_avatar_tile():
        tile = framed_avatar(avatar, 104, 6, 22, empty, mark_outline)
        place(canvas, with_drop_shadow(tile, 6), 30, 22, 104, 104, rotate=-4)

    if not avatar_on_top:
        draw_avatar_tile()

    outline = rgba("#5E37B8")
    style = dict(line_height=1, stroke=8, stroke_color=outline, shadow=4)
    room = max_right - 120 - 2 * 34
    text = drawable_text(username or "", DISPLAY) or "Unknown"
    name = None
    if face != DISPLAY:
        # Sized to stand as tall as the card font would in the 46px slot.
        name = fit_name_in_face(text, face, room,
                                {k: v for k, v in style.items() if k != "line_height"},
                                size=46, min_size=20)
    if name is None:
        name = (fit_text(text, DISPLAY, 46, room, min_size=30, **style)
                or ellipsize(text, DISPLAY, 30, room, **style))
    # padding 10px 34px 6px; a shrunk name stays centred in the 46px slot.
    width, height = 34 + name.width + 34, 10 + 46 + 6
    at = (34, 10 + (46 - name.height) / 2)
    body = strip(width, height, rgba("#A57CF7"), CLIP_BANNER,
                 (lambda image, draw: name.draw(draw, *at)) if with_name else None)
    place(canvas, with_drop_shadow(body, 5), 120, 30, width, height, rotate=-1.5)

    if avatar_on_top:
        draw_avatar_tile()
    draw_glowing_text(canvas, [(Text(subtitle, HAND, 26), 154, 100)], text_outline)
    return name, at, lambda x, y: turn_point(x, y, 120, 30, width, height, -1.5)


def draw_badges_progress(canvas, unlocked, total):
    """The "33 / 38" count over the jagged progress bar, right-aligned."""
    outline = rgba("#5E37B8")
    style = dict(line_height=1, stroke=8, stroke_color=outline, shadow=4)
    big = Text(format_count(unlocked), DISPLAY, 38, **style)
    small = Text(f" / {format_count(total)}", DISPLAY, 26, **style)
    right, top = BADGES_WIDTH - 30, 30
    draw = ImageDraw.Draw(canvas)
    big.draw(draw, right - small.width - big.width, top)
    # The smaller span sits on the big number's baseline.
    small.draw(draw, right - small.width, top + big.baseline - small.baseline)

    percent = min(100, round(100 * unlocked / total)) if total else 0
    bar_width, bar_height, fill_height = 300, 32, 22
    # width: barPercent% (percent - 1, so the jagged end stays inside the
    # track), at least 46px so the label fits.
    fill_width = min(bar_width - 10, max(46, bar_width * max(0, percent - 1) / 100))
    label = Text(f"{percent}%", DISPLAY, 15, stroke=5, stroke_color=rgba("#3F8F1E"))

    def fill_content(image, draw):
        # The shine: left 6px, right 12px, top 3px, 5px tall, 45% white.
        shine_width = fill_width - 18
        if shine_width > 5:
            shine = clip_to(solid(shine_width, 5, (255, 255, 255, 115)),
                            rounded_mask(shine_width, 5, 2.5))
            image.alpha_composite(shine, (px(6), px(3)))
        label.draw(draw, fill_width - 12 - label.width,
                   (fill_height - label.height - 3) / 2 + 3)

    def track_content(image, draw):
        image.alpha_composite(strip(fill_width, fill_height, rgba("#8BE04E"), CLIP_BAR_FILL,
                                    fill_content), (px(5), px(5)))

    bar = strip(bar_width, bar_height, outline, CLIP_BAR, track_content)
    place(canvas, with_drop_shadow(bar, 4), right - bar_width, top + 38 + 8,
          bar_width, bar_height, rotate=-1)


def compose_badges_card(*, username, avatar_png=None, background_png=None, items=(),
                        unlocked=0, total=0, page=1, pages=1, with_name=True,
                        name_face=DISPLAY):
    """The card, and (name, at, to_canvas) for animating the name."""
    avatar = open_image(avatar_png)
    canvas, text_outline = player_backdrop(username, avatar, open_image(background_png),
                                           BADGES_WIDTH, BADGES_HEIGHT)
    # The avatar overlaps the banner's end, as on the profile card.
    placed_name = draw_badges_header(canvas, username, avatar, text_outline,
                                     avatar_on_top=True, with_name=with_name,
                                     face=name_face)
    draw_badges_progress(canvas, unlocked, total)
    draw_badge_grid(canvas, list(items)[:BADGES_PER_PAGE])
    footer = Text(f"page {page} / {pages}", HAND, 21)
    draw_glowing_text(canvas, [(footer, BADGES_WIDTH - 36 - footer.width,
                                BADGES_HEIGHT - 12 - footer.height)], text_outline)
    return clip_to(canvas, rounded_mask(BADGES_WIDTH, BADGES_HEIGHT, 24)), placed_name


def render_badges_card_animated(effect, **fields):
    """The badges card with the player's username effect playing on the
    name banner, as animated WebP bytes (half resolution, like the
    profile's), drawn the way the medals card's is."""
    with ANIMATION_LOCK:
        card, (name, at, to_canvas) = compose_badges_card(
            with_name=False, name_face=effect.get("font") or DISPLAY, **fields)
        frames_count, delay, cycles = plan_loop(effect)
        animated = AnimatedName(card, name, at, effect, cycles, outline=rgba("#5E37B8"),
                                stroke_scale=46 / NAME_SIZE, to_canvas=to_canvas,
                                rotate=-1.5)
        return encode_name_animation(card, [animated], frames_count, delay)


def render_badges_card(**fields):
    """One page of a player's badges and achievements as PNG bytes.

    `items` is up to BADGES_PER_PAGE dicts in the order to show them:
    name, earned, circle (True for round badge art, False for a square map
    thumbnail), color (hex, the placeholder's fill when the art is missing;
    the outline is always white) and icon_png (bytes, or None for that
    placeholder; a map without one gets the map card's empty-photo sky).
    `background_png` is the profile's chosen map thumbnail; the backdrop
    follows the profile card's (player_backdrop). `unlocked` / `total`
    drive the count and the bar, `page` / `pages` the footer. Username
    effects are ignored here; see render_badges_card_animated.
    """
    card, _ = compose_badges_card(**fields)
    out = io.BytesIO()
    card.save(out, format="PNG", optimize=False, compress_level=6)
    return out.getvalue()


# ---------------------------------------------------------------- medals card

MEDALS_WIDTH, MEDALS_HEIGHT = 960, 640
# 5 columns x 2 rows of polaroids; the grid is 900px wide at (30, 172), gaps 20px 30px.
CUP_COLUMNS, CUP_ROWS = 5, 2
CUPS_PER_PAGE = CUP_COLUMNS * CUP_ROWS
CUP_GRID_LEFT, CUP_GRID_TOP, CUP_GRID_WIDTH = 30, 172, 900
CUP_GAP_X, CUP_GAP_Y = 20, 30
CUP_WIDTH = (CUP_GRID_WIDTH - CUP_GAP_X * (CUP_COLUMNS - 1)) / CUP_COLUMNS
# padding 7px 7px 6px around a 100px photo, a 5px gap, then the two lines:
# 13px at line-height 1.1, and 15px at 1.15 with 2px on top.
CUP_PHOTO_WIDTH, CUP_PHOTO_HEIGHT = CUP_WIDTH - 14, 100
CUP_HEIGHT = 7 + CUP_PHOTO_HEIGHT + 5 + 13 * 1.1 + 2 + 15 * 1.15 + 6
# The .cup:nth-child(5n+k) tilts, column by column.
CUP_TILTS = (-2, 1.5, -1, 2, -1.5)
CUP_INK = "#6B45C9"
# The medal pinned over the polaroid's top-right corner: 52px at
# right -14px, top -18px, turned 12deg. The polaroid's layer is padded this
# much on every side so the medal fits on it.
CUP_MEDAL_SIZE = 52
CUP_PAD = 34
# (icon, strip colour, outline colour, tilt), best first: the totals'
# order, and the medal tiers' (0 is diamond).
MEDAL_TOTALS = (
    ("medal-diamond", "#A988D9", "#5E3C93", -1.5),
    ("medal-gold", "#FFD64F", "#A87A00", 1),
    ("medal-silver", "#B3B8C2", "#5E6573", -1),
    ("medal-bronze", "#D98A5B", "#8F4A1F", 1.5),
)


def draw_medal_totals(canvas, counts):
    """The four tier strips, right-aligned at the top. Returns their left edge."""
    pills = []
    for (icon, fill, outline, tilt), count in zip(MEDAL_TOTALS, counts):
        label = Text(format_count(count), DISPLAY, 26, stroke=6, stroke_color=rgba(outline))
        pills.append((icon, fill, tilt, label))
    # The 44px icon has -9px -4px margins, so it takes a 36 x 26 slot and
    # spills over the strip, whose torn outline cuts it, as clip-path does.
    inner = max(26, max(label.height + 3 for *_, label in pills))
    height = 8 + inner + 8
    widths = [14 + 36 + 7 + label.width + 14 for *_, label in pills]
    left = MEDALS_WIDTH - 30 - (sum(widths) + 10 * (len(pills) - 1))
    first = left
    for (icon, fill, tilt, label), width in zip(pills, widths):
        def content(image, draw, icon=icon, label=label):
            paste_icon(image, profile_icon(icon, 44), 14 - 4, 8 + (inner - 26) / 2 - 9)
            label.draw(draw, 14 + 36 + 7, 8 + (inner - label.height - 3) / 2 + 3)
        body = strip(width, height, rgba(fill), CLIP_MEDAL, content)
        place(canvas, with_drop_shadow(body, 4), left, 40, width, height, rotate=tilt)
        left += width + 10
    return first


@functools.lru_cache(maxsize=1)
def cup_photo_placeholder():
    """A map with no thumbnail: the map card's empty-photo sky, map icon centred."""
    image = map_backdrop(*NO_THUMBNAIL_PHOTO_COLORS, CUP_PHOTO_WIDTH, CUP_PHOTO_HEIGHT)[0].copy()
    icon = 60
    paste_icon(image, map_icon("map-blue", icon),
               (CUP_PHOTO_WIDTH - icon) / 2, (CUP_PHOTO_HEIGHT - icon) / 2)
    return image


@functools.lru_cache(maxsize=4)
def pinned_medal(tier):
    icon = profile_icon(MEDAL_TOTALS[tier][0], CUP_MEDAL_SIZE)
    return icon.rotate(-12, resample=Image.BICUBIC, expand=True)


def cup_polaroid(item):
    """One white polaroid: the photo, `#number · detail`, the map name."""
    paper = clip_to(solid(CUP_WIDTH, CUP_HEIGHT, rgba("#FFFDF4")),
                    rounded_mask(CUP_WIDTH, CUP_HEIGHT, 5))
    thumbnail = open_image(item.get("thumbnail_png"))
    if thumbnail is not None:
        photo = solid(CUP_PHOTO_WIDTH, CUP_PHOTO_HEIGHT, rgba("#2B3F86"))
        photo.alpha_composite(cover_crop(thumbnail, photo.width, photo.height))
    else:
        photo = cup_photo_placeholder().copy()
    paper.alpha_composite(clip_to(photo, rounded_mask(CUP_PHOTO_WIDTH, CUP_PHOTO_HEIGHT, 3)),
                          (px(7), px(7)))

    ink = rgba(CUP_INK)
    draw = ImageDraw.Draw(paper)
    left, top = 7 + 3, 7 + CUP_PHOTO_HEIGHT + 5
    # "#285" in the card font, " · 13/11/2026" in the hand font, on one baseline.
    number = Text(f"#{item.get('number', '?')}", DISPLAY, 13, fill=ink)
    detail = item.get("detail")
    room = CUP_PHOTO_WIDTH - 6 - number.width
    after = ellipsize(f" · {detail}" if detail else "", HAND, 13, room,
                      line_height=1.1, fill=ink)
    number.draw(draw, left, top + after.baseline - number.baseline)
    after.draw(draw, left + number.width, top)

    name = drawable_text(item.get("name") or "", DISPLAY) or "Unknown Map"
    title = ellipsize(name, DISPLAY, 15, CUP_PHOTO_WIDTH - 6, line_height=1.15,
                      stroke=5, stroke_color=ink)
    title.draw(draw, left, top + 13 * 1.1 + 2)
    return paper


def draw_cup(canvas, item, index, left, top):
    """A polaroid at (left, top), tilted by column, with its medal pinned
    on when it has one (`tier`)."""
    layer = with_drop_shadow(cup_polaroid(item), 6, pad=CUP_PAD)
    tier = item.get("tier")
    if tier in range(len(MEDAL_TOTALS)):
        medal = pinned_medal(tier)
        # The medal box's centre: right -14px, top -18px, 52px square.
        cx = CUP_PAD + CUP_WIDTH + 14 - CUP_MEDAL_SIZE / 2
        cy = CUP_PAD - 18 + CUP_MEDAL_SIZE / 2
        layer.alpha_composite(medal, (px(cx) - medal.width // 2, px(cy) - medal.height // 2))
    place(canvas, layer, left, top, CUP_WIDTH, CUP_HEIGHT,
          rotate=CUP_TILTS[index % CUP_COLUMNS])


def draw_cup_grid(canvas, items):
    for index, item in enumerate(items[:CUPS_PER_PAGE]):
        row, column = divmod(index, CUP_COLUMNS)
        draw_cup(canvas, item, index,
                 CUP_GRID_LEFT + column * (CUP_WIDTH + CUP_GAP_X),
                 CUP_GRID_TOP + row * (CUP_HEIGHT + CUP_GAP_Y))


def draw_empty_note(canvas, text):
    """The empty state, centred where the grid would be."""
    note = Text(text, DISPLAY, 40, line_height=1, stroke=8,
                stroke_color=rgba("#5E37B8"), shadow=4)
    note.draw(ImageDraw.Draw(canvas), (MEDALS_WIDTH - note.width) / 2, 300)


def compose_grid_card(canvas, text_outline, *, title, avatar, subtitle, draw_corner,
                      items, empty_note, page=1, pages=1, with_name=True,
                      name_face=DISPLAY):
    """The polaroid-grid card shared by the medals and maps cards, on a
    backdrop already drawn: the header (avatar over the name banner, as on
    the profile card), whatever `draw_corner(canvas)` puts top-right (it
    returns its left edge), up to ten polaroids, the page footer.

    Returns the card and (name, at, to_canvas) for animating the name.
    """
    corner_left = draw_corner(canvas)
    placed_name = draw_badges_header(
        canvas, title, avatar, text_outline,
        subtitle=subtitle, max_right=corner_left - 16,
        empty="#0F1B33", mark_outline="#2A3B5E", avatar_on_top=True,
        with_name=with_name, face=name_face)
    items = list(items)
    if items:
        draw_cup_grid(canvas, items)
    else:
        draw_empty_note(canvas, empty_note)
    footer = Text(f"page {page} / {pages}", HAND, 21)
    draw_glowing_text(canvas, [(footer, MEDALS_WIDTH - 36 - footer.width,
                                MEDALS_HEIGHT - 12 - footer.height)], text_outline)
    return clip_to(canvas, rounded_mask(MEDALS_WIDTH, MEDALS_HEIGHT, 24)), placed_name


def render_grid_animated(compose, effect, fields):
    """A grid card with the username effect playing on the name banner, as
    animated WebP bytes (half resolution, like the profile's). The banner
    is tilted, so each frame draws the name upright on a small patch and
    turns it with the strip, as the map card does.

    The name's patch keeps clear of the avatar: the name starts 34px into
    the banner, past where the tile's corner reaches.
    """
    with ANIMATION_LOCK:
        card, (name, at, to_canvas) = compose(
            with_name=False, name_face=effect.get("font") or DISPLAY, **fields)
        frames_count, delay, cycles = plan_loop(effect)
        animated = AnimatedName(card, name, at, effect, cycles, outline=rgba("#5E37B8"),
                                stroke_scale=46 / NAME_SIZE, to_canvas=to_canvas,
                                rotate=-1.5)
        return encode_name_animation(card, [animated], frames_count, delay)


def png_bytes(card):
    out = io.BytesIO()
    card.save(out, format="PNG", optimize=False, compress_level=6)
    return out.getvalue()


def compose_medals_card(*, username, avatar_png=None, counts=(0, 0, 0, 0), cups=(),
                        page=1, pages=1, background_png=None, with_name=True,
                        name_face=DISPLAY):
    avatar = open_image(avatar_png)
    # The profile card's background (player_backdrop), as the badges card has.
    canvas, text_outline = player_backdrop(username, avatar, open_image(background_png),
                                           MEDALS_WIDTH, MEDALS_HEIGHT)
    items = [dict(cup, number=cup.get("cup", "?"), detail=cup.get("date") or "unknown date")
             for cup in cups]
    return compose_grid_card(
        canvas, text_outline, title=username, avatar=avatar, subtitle="Daily Cup Medals",
        draw_corner=lambda canvas: draw_medal_totals(canvas, counts), items=items,
        empty_note="No Daily Cup medals yet", page=page, pages=pages,
        with_name=with_name, name_face=name_face)


def render_medals_card_animated(effect, **fields):
    """The medals card with the player's username effect playing on the
    name, as animated WebP bytes."""
    return render_grid_animated(compose_medals_card, effect, fields)


def render_medals_card(**fields):
    """One page of a player's Daily Cup medals as PNG bytes.

    `counts` is (diamond, gold, silver, bronze). `cups` is up to
    CUPS_PER_PAGE dicts, newest first: cup (the cup's number), date (text,
    e.g. "13/11/2026"), name (the map's), tier (0 diamond .. 3 bronze) and
    thumbnail_png (bytes, or None for the empty-photo sky). No cups draws
    the empty state. `page` / `pages` drive the footer. `background_png`
    is the profile's chosen map thumbnail; the backdrop follows the
    profile card's (player_backdrop).
    """
    return png_bytes(compose_medals_card(**fields)[0])


# ---------------------------------------------------------------- maps grid card

# The label naming the card, top right where the medals card has its totals:
# a light blue strip, its text outlined in the blue map icon's own ink.
CORNER_LABEL_FILL, CORNER_LABEL_OUTLINE = "#6CC4F4", PLACEHOLDER_BLUE


def draw_corner_label(canvas, text):
    """A torn strip with the map icon and the card's name, right-aligned at
    the top in the medal totals' style. Returns its left edge."""
    outline = rgba(CORNER_LABEL_OUTLINE)
    label = Text(text.upper(), DISPLAY, 26, stroke=6, stroke_color=outline)
    inner = max(26, label.height + 3)
    height = 8 + inner + 8
    width = 14 + 36 + 7 + label.width + 16
    left = MEDALS_WIDTH - 30 - width

    def content(image, draw):
        paste_icon(image, map_icon("map-blue", 40), 14 - 2, (height - 40) / 2)
        label.draw(draw, 14 + 36 + 7, 8 + (inner - label.height - 3) / 2 + 3)

    body = strip(width, height, rgba(CORNER_LABEL_FILL), CLIP_MEDAL, content)
    place(canvas, with_drop_shadow(body, 4), left, 40, width, height, rotate=1.5)
    return left


def map_grid_items(maps):
    """The polaroids for a page of maps: `#id · 1.2K plays`, the name, and
    the privacy of any map that isn't public."""
    items = []
    for entry in maps:
        plays = entry.get("plays")
        detail = f"{compact_count(plays or 0)} play{'' if plays == 1 else 's'}"
        if entry.get("privacy") and entry["privacy"] != "Public":
            detail += f" · {entry['privacy'].lower()}"
        items.append({"number": entry.get("id", "?"), "detail": detail,
                      "name": entry.get("name"), "thumbnail_png": entry.get("thumbnail_png")})
    return items


def compose_maps_card(*, title, label, subtitle, maps=(), page=1, pages=1,
                      avatar_png=None, background_png=None, search=False,
                      with_name=True, name_face=DISPLAY):
    if search:
        # No player behind a search: the map card's empty-photo sky, and the
        # map placeholder in the avatar's frame.
        backdrop, text_outline = map_backdrop(*NO_THUMBNAIL_COLORS, MEDALS_WIDTH, MEDALS_HEIGHT)
        canvas, avatar = backdrop.copy(), map_placeholder(104)
    else:
        avatar = open_image(avatar_png)
        canvas, text_outline = player_backdrop(title, avatar, open_image(background_png),
                                               MEDALS_WIDTH, MEDALS_HEIGHT)
    return compose_grid_card(
        canvas, text_outline, title=title, avatar=avatar, subtitle=subtitle,
        draw_corner=lambda canvas: draw_corner_label(canvas, label),
        items=map_grid_items(maps), empty_note="No maps yet", page=page, pages=pages,
        with_name=with_name, name_face=name_face)


def render_maps_card_animated(effect, **fields):
    """The maps card with the creator's username effect playing on their
    name, as animated WebP bytes."""
    return render_grid_animated(compose_maps_card, effect, fields)


def render_maps_card(**fields):
    """One page of a map grid (a player's maps, or a name search) as PNG bytes.

    `title` fills the name banner: the player's name, or the search. `label`
    names the card in the top-right strip ("Created maps", "Map search").
    `maps` is up to CUPS_PER_PAGE dicts: id, name, plays, privacy and
    thumbnail_png (bytes, or None for the empty-photo sky). `search` swaps
    the player's backdrop and avatar for the map card's sky and map icon;
    otherwise `avatar_png` / `background_png` give the profile's look.
    """
    return png_bytes(compose_maps_card(**fields)[0])


# ---------------------------------------------------------------- versus card

# The template's 640px, less the 40px the grass hill took between the
# papers and the summary.
VERSUS_WIDTH, VERSUS_HEIGHT = 960, 600
# (icon, label), in the rows' order: what /compare lines up. The first four,
# like the winner's crown, are white icons outlined in each side's ink, from
# assets/versus as "<icon>-<outline hex>.png"; the medals are the profile's.
VERSUS_STATS = (
    ("trophy", "Wins"),
    ("fire", "Win streak"),
    ("star", "Stars"),
    ("arrow-up", "All-time stars"),
    ("medal-diamond", "Diamond medals"),
    ("medal-gold", "Gold medals"),
    ("medal-silver", "Silver medals"),
    ("medal-bronze", "Bronze medals"),
)
# Each player's paper: 392px wide, 30px down, 34px in from its side, tilted
# away from the middle. padding 18px 20px 20px; an 84px avatar row with 8px
# under it; 40px rows 6px apart.
PAPER_WIDTH, PAPER_TOP, PAPER_INSET, PAPER_TILT = 392, 30, 34, 2.5
PAPER_PAD_X, PAPER_PAD_TOP, PAPER_PAD_BOTTOM = 20, 18, 20
PAPER_INNER = PAPER_WIDTH - 2 * PAPER_PAD_X
VERSUS_AVATAR = 84
VERSUS_ROW, VERSUS_GAP = 40, 6
VERSUS_ROWS_TOP = PAPER_PAD_TOP + VERSUS_AVATAR + 8 + VERSUS_GAP
PAPER_HEIGHT = (VERSUS_ROWS_TOP + len(VERSUS_STATS) * VERSUS_ROW
                + (len(VERSUS_STATS) - 1) * VERSUS_GAP + PAPER_PAD_BOTTOM)
CLIP_PAPER = ((0, 1), (25, 0), (50, 1.2), (75, 0), (100, 1), (99.2, 50), (100, 99),
              (75, 100), (50, 98.8), (25, 100), (0, 99), (0.8, 50))
# The ragged line the right player's half starts at, as clip-path
# percentages of the card (the polygon closes along the right edge).
CLIP_RIGHT_HALF = ((52, 0), (100, 0), (100, 100), (48, 100), (49.5, 82), (47.5, 64),
                   (50.5, 46), (48.5, 28), (51, 12))
# Each half's backdrop is drawn this wide from its own edge of the card, so
# a map thumbnail is centred on the player's side; it reaches past the line.
HALF_WIDTH = 508
VERSUS_NAME_SIZE, VERSUS_NAME_MIN = 30, 24
# (paper fill, outline) for the left and right player.
VERSUS_SIDES = (("#6CC4F4", "#2A78B8"), ("#FF7A6B", "#C23A2E"))
VS_PURPLE, VS_INK = "#A57CF7", "#5E37B8"


def versus_icon(name, outline_hex, size):
    """A row's icon: the medals are the profile's, the rest come outlined
    in the side's ink."""
    if name.startswith("medal-"):
        return profile_icon(name, size)
    return load_icon("versus", f"{name}-{outline_hex.lstrip('#').upper()}", size)


def versus_paper_left(side):
    return PAPER_INSET if side == 0 else VERSUS_WIDTH - PAPER_INSET - PAPER_WIDTH


def versus_value_text(value, outline, room):
    """A stat's number at 21px, shortened (1.2M) and then shrunk if it
    doesn't fit `room`. None (a stat that couldn't be read) is "?"."""
    style = dict(stroke=6, stroke_color=outline)
    if value is None:
        return Text("?", DISPLAY, 21, **style)
    text = format_count(value)
    if Text(text, DISPLAY, 21, **style).width > room:
        text = compact_count(value)
    return (fit_text(text, DISPLAY, 21, room, min_size=15, **style)
            or Text(text, DISPLAY, 15, **style))


def versus_name(username, outline, effect):
    """The name for the paper: 30px, shrunk to 24px and then cut with "…" to
    stay on the paper; in the effect's font when it has one."""
    room = PAPER_INNER - VERSUS_AVATAR - 14
    style = dict(stroke=7, stroke_color=outline, shadow=4)
    text = drawable_text(username or "", DISPLAY) or "Unknown"
    face = (effect or {}).get("font") or DISPLAY
    if face != DISPLAY:
        name = fit_name_in_face(text, face, room, style, size=VERSUS_NAME_SIZE,
                                min_size=VERSUS_NAME_MIN - 4)
        if name is not None:
            return name
    return (fit_text(text, DISPLAY, VERSUS_NAME_SIZE, room, min_size=VERSUS_NAME_MIN,
                     line_height=1, **style)
            or ellipsize(text, DISPLAY, VERSUS_NAME_MIN, room, line_height=1, **style))


def versus_paper(side, player, values, wins, score, name):
    """One player's paper: avatar, name (unless it animates), score, rows.
    Returns the paper and the name box's top-left on it."""
    fill, outline_hex = VERSUS_SIDES[side]
    outline = rgba(outline_hex)
    avatar = framed_avatar(open_image(player.get("avatar_png")), VERSUS_AVATAR, 6, 20,
                           "#2A2F4A", "#454D73")
    won = Text(f"{score} stat{'' if score == 1 else 's'} won", HAND, 20,
               stroke=4, stroke_color=outline)
    # The name and the score as a column centred on the avatar.
    column_top = PAPER_PAD_TOP + (VERSUS_AVATAR - VERSUS_NAME_SIZE - won.height) / 2
    text_left = PAPER_PAD_X + VERSUS_AVATAR + 14
    name_at = (text_left, column_top + (VERSUS_NAME_SIZE - name.height) / 2)
    crown = versus_icon("crown", outline_hex, 28)

    def content(image, draw):
        place(image, with_drop_shadow(avatar, 5, color=LIGHT_SHADOW),
              PAPER_PAD_X, PAPER_PAD_TOP, VERSUS_AVATAR, VERSUS_AVATAR)
        if not player.get("effect"):
            name.draw(draw, *name_at)
        won.draw(draw, text_left, column_top + VERSUS_NAME_SIZE)
        for index, ((icon, label), value, best) in enumerate(zip(VERSUS_STATS, values, wins)):
            top = VERSUS_ROWS_TOP + index * (VERSUS_ROW + VERSUS_GAP)
            row = clip_to(solid(PAPER_INNER, VERSUS_ROW, (255, 255, 255, 82 if best else 20)),
                          rounded_mask(PAPER_INNER, VERSUS_ROW, 8))
            image.alpha_composite(row, (px(PAPER_PAD_X), px(top)))
            left = PAPER_PAD_X + 8
            paste_icon(image, versus_icon(icon, outline_hex, 32), left,
                       top + (VERSUS_ROW - 32) / 2)
            caption = Text(label, HAND, 18, stroke=4, stroke_color=outline)
            caption.draw(draw, left + 40, top + (VERSUS_ROW - caption.height) / 2)
            # padding-right 12px; the crown's -4px margin pulls it 4px past that.
            right = PAPER_PAD_X + PAPER_INNER - 12
            if best:
                paste_icon(image, crown, right + 4 - 28, top + (VERSUS_ROW - 28) / 2)
                right += 4 - 28 - 8
            number = versus_value_text(value, outline, right - (left + 40 + caption.width + 8))
            # padding-top 3px, centred along with it.
            number.draw(draw, right - number.width,
                        top + (VERSUS_ROW - number.height - 3) / 2 + 3)

    return strip(PAPER_WIDTH, PAPER_HEIGHT, rgba(fill), CLIP_PAPER, content), name_at


# A match result's paper, in place of the stat rows: the score big in the
# middle, the winner's crown over it, and a pill at the bottom saying how
# that side's match ended.
MATCH_SCORE_SIZE, MATCH_SCORE_MIN = 210, 96
MATCH_CROWN = 72
MATCH_PILL = 52


def match_paper(side, player, outcome, name):
    """One player's paper on a match result: avatar, name (unless it
    animates), the seed line, the score and the outcome pill. `outcome` is
    a dict: won, score (text: "2", "FF", ...), note (the pill) and
    subtitle. Returns the paper and the name box's top-left on it."""
    fill, outline_hex = VERSUS_SIDES[side]
    outline = rgba(outline_hex)
    won = bool(outcome.get("won"))
    avatar = framed_avatar(open_image(player.get("avatar_png")), VERSUS_AVATAR, 6, 20,
                           "#2A2F4A", "#454D73")
    subtitle = Text(outcome.get("subtitle") or "", HAND, 20, stroke=4, stroke_color=outline)
    column_top = PAPER_PAD_TOP + (VERSUS_AVATAR - VERSUS_NAME_SIZE - subtitle.height) / 2
    text_left = PAPER_PAD_X + VERSUS_AVATAR + 14
    name_at = (text_left, column_top + (VERSUS_NAME_SIZE - name.height) / 2)

    score_text = str(outcome.get("score") or "")
    style = dict(line_height=1, stroke=16, stroke_color=outline, shadow=8)
    score = (fit_text(score_text, DISPLAY, MATCH_SCORE_SIZE, PAPER_INNER - 20,
                      min_size=MATCH_SCORE_MIN, **style)
             or ellipsize(score_text, DISPLAY, MATCH_SCORE_MIN, PAPER_INNER - 20, **style))
    pill_top = PAPER_HEIGHT - PAPER_PAD_BOTTOM - MATCH_PILL
    note = ellipsize(outcome.get("note") or "", DISPLAY, 26, PAPER_INNER - 40,
                     stroke=7, stroke_color=outline)
    crown = versus_icon("crown", outline_hex, MATCH_CROWN) if won else None
    # The crown and the score as one column, centred between the avatar row
    # and the pill; the crown tucks 10px into the score's line box.
    room_top, room_bottom = VERSUS_ROWS_TOP, pill_top - 8
    stack = score.height + (MATCH_CROWN - 10 if won else 0)
    stack_top = room_top + (room_bottom - room_top - stack) / 2

    def content(image, draw):
        place(image, with_drop_shadow(avatar, 5, color=LIGHT_SHADOW),
              PAPER_PAD_X, PAPER_PAD_TOP, VERSUS_AVATAR, VERSUS_AVATAR)
        if not player.get("effect"):
            name.draw(draw, *name_at)
        subtitle.draw(draw, text_left, column_top + VERSUS_NAME_SIZE)
        score_top = stack_top
        if crown is not None:
            place(image, crown, (PAPER_WIDTH - MATCH_CROWN) / 2, stack_top,
                  MATCH_CROWN, MATCH_CROWN, rotate=-8 if side == 0 else 8)
            score_top += MATCH_CROWN - 10
        # The score's own drop shadow sits under it, so the box is centred
        # on the glyphs without it.
        score.draw(draw, (PAPER_WIDTH - score.width) / 2, score_top + 10)
        pill = clip_to(solid(PAPER_INNER, MATCH_PILL, (255, 255, 255, 82 if won else 20)),
                       rounded_mask(PAPER_INNER, MATCH_PILL, 12))
        image.alpha_composite(pill, (px(PAPER_PAD_X), px(pill_top)))
        note.draw(draw, (PAPER_WIDTH - note.width) / 2,
                  pill_top + (MATCH_PILL - note.height - 3) / 2 + 3)

    return strip(PAPER_WIDTH, PAPER_HEIGHT, rgba(fill), CLIP_PAPER, content), name_at


def draw_versus_backdrop(canvas, players):
    """Each player's profile background on their half, split along the
    ragged line."""
    for side, player in enumerate(players):
        half, _ = player_backdrop(player.get("username"), open_image(player.get("avatar_png")),
                                  open_image(player.get("background_png")),
                                  HALF_WIDTH, VERSUS_HEIGHT)
        if side == 0:
            canvas.alpha_composite(half)
            continue
        layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
        layer.alpha_composite(half, (px(VERSUS_WIDTH - HALF_WIDTH), 0))
        canvas.alpha_composite(clip_to(layer, polygon_mask(VERSUS_WIDTH, VERSUS_HEIGHT,
                                                           CLIP_RIGHT_HALF)))


def draw_vs_sticker(canvas):
    """The VS disc between the papers: a 104px purple circle in a 7px white
    border, a 4px purple ring round that, a 7px drop shadow, turned -8deg."""
    pad = 12
    size = 104 + 2 * pad
    layer = Image.new("RGBA", (px(size), px(size)), (0, 0, 0, 0))

    def disc(diameter, color, dy=0):
        def paint(draw, k):
            draw.ellipse((0, 0, diameter * k - 1, diameter * k - 1), fill=255)
        offset = (size - diameter) / 2
        body = clip_to(solid(diameter, diameter, color), shape_mask(diameter, diameter, paint))
        layer.alpha_composite(body, (px(offset), px(offset + dy)))

    # The box shadows: the ring under the drop shadow, both under the disc.
    disc(112, rgba(VS_INK))
    disc(104, SHADOW, dy=7)
    disc(104, WHITE)
    disc(90, rgba(VS_PURPLE))
    vs = Text("VS", DISPLAY, 40, stroke=8, stroke_color=rgba(VS_INK))
    vs.draw(ImageDraw.Draw(layer), (size - vs.width) / 2, (size - vs.height - 6) / 2 + 6)
    place(canvas, layer, VERSUS_WIDTH / 2 - size / 2, 250 - pad, size, size, rotate=-8)


def draw_versus_footer(canvas, text):
    """The summary on a purple strip at the bottom, centred, -1deg."""
    label = ellipsize(text, DISPLAY, 22, VERSUS_WIDTH - 200,
                      stroke=6, stroke_color=rgba(VS_INK))
    width, height = 26 + label.width + 26, 6 + label.height + 3
    body = strip(width, height, rgba(VS_PURPLE), CLIP_MEDAL,
                 lambda image, draw: label.draw(draw, 26, 6))
    place(canvas, with_drop_shadow(body, 4), (VERSUS_WIDTH - width) / 2,
          VERSUS_HEIGHT - 14 - height, width, height, rotate=-1)


def versus_results(left_values, right_values):
    """Per row, (left wins, right wins), on the raw numbers: a tie, or a
    value that couldn't be read (None), crowns nobody."""
    return [(False, False) if a is None or b is None else (a > b, b > a)
            for a, b in zip(left_values, right_values)]


def versus_summary(players, scores):
    names = [drawable_text(p.get("username") or "", DISPLAY) or "Unknown" for p in players]
    if scores[0] == scores[1]:
        return f"Tied {scores[0]}–{scores[1]}"
    lead = 0 if scores[0] > scores[1] else 1
    return f"{names[lead]} leads {scores[lead]}–{scores[1 - lead]}"


def _versus_to_canvas(left_edge, tilt, x, y):
    return turn_point(x, y, left_edge, PAPER_TOP, PAPER_WIDTH, PAPER_HEIGHT, tilt)


def compose_versus_card(*, left, right, match=None):
    """The card, and an AnimatedName spec for each player with an effect
    (whose name is left off the card). With `match` (see
    render_versus_card) the papers show a match result, not stats."""
    players = (left, right)
    if match is None:
        count = len(VERSUS_STATS)
        values = [(tuple(p.get("stats") or ()) + (None,) * count)[:count] for p in players]
        results = versus_results(*values)
        scores = [sum(r[side] for r in results) for side in (0, 1)]

    canvas = Image.new("RGBA", (px(VERSUS_WIDTH), px(VERSUS_HEIGHT)), (0, 0, 0, 0))
    draw_versus_backdrop(canvas, players)
    specs = []
    for side, player in enumerate(players):
        outline = rgba(VERSUS_SIDES[side][1])
        effect = player.get("effect")
        name = versus_name(player.get("username"), outline, effect)
        if match is None:
            paper, name_at = versus_paper(side, player, values[side],
                                          [r[side] for r in results], scores[side], name)
        else:
            paper, name_at = match_paper(side, player, match["sides"][side], name)
        left_edge = versus_paper_left(side)
        tilt = -PAPER_TILT if side == 0 else PAPER_TILT
        place(canvas, with_drop_shadow(paper, 7), left_edge, PAPER_TOP,
              PAPER_WIDTH, PAPER_HEIGHT, rotate=tilt)
        if effect:
            specs.append(dict(
                name=name, at=name_at, effect=effect, outline=outline, rotate=tilt,
                to_canvas=functools.partial(_versus_to_canvas, left_edge, tilt)))
    draw_vs_sticker(canvas)
    draw_versus_footer(canvas, versus_summary(players, scores) if match is None
                       else match.get("summary") or "")
    return clip_to(canvas, rounded_mask(VERSUS_WIDTH, VERSUS_HEIGHT, 24)), specs


def render_versus_card(*, left, right, match=None):
    """Two players' stats side by side, as (image bytes, extension).

    `left` and `right` are dicts: username, avatar_png, background_png (the
    profile's chosen map thumbnail; each half follows that player's profile
    backdrop, player_backdrop), stats (the VERSUS_STATS values in order,
    None for one that couldn't be read) and effect (a username_effects
    effect, or None). Rows are won on the raw numbers. With an effect on
    either name the card is a half-size animated WebP, as the leaderboard's
    is; otherwise a PNG.

    `match` makes it a tournament match's result: a dict with `sides`, one
    dict per player (won, score -- the text shown big, "2" or "FF" --,
    note for the pill under it, subtitle under the name), and `summary`,
    the strip at the bottom. Its players need no stats.
    """
    if not (left.get("effect") or right.get("effect")):
        return png_bytes(compose_versus_card(left=left, right=right, match=match)[0]), "png"
    with ANIMATION_LOCK:
        card, specs = compose_versus_card(left=left, right=right, match=match)
        frames_count, delay, cycles = plan_shared_loop([spec["effect"] for spec in specs])
        names = [
            AnimatedName(card, spec["name"], spec["at"], spec["effect"], spec_cycles,
                         outline=spec["outline"], stroke_scale=VERSUS_NAME_SIZE / NAME_SIZE,
                         to_canvas=spec["to_canvas"], rotate=spec["rotate"],
                         keep_outline=True)
            for spec, spec_cycles in zip(specs, cycles)
        ]
        still = card.resize((card.width // 2, card.height // 2), Image.LANCZOS)
        del card

        def draw_frame(index, image):
            for name in names:
                image.paste(name.patch(index / frames_count), name.at)

        return encode_lazy_animation(still, frames_count, draw_frame, delay), "webp"


# ---------------------------------------------------------------- game stats card

# 960x640: the game thumbnail as a 270px banner with a torn bottom edge, the
# icon and name over its bottom-left, then two rows of strips over the
# thumbnail's colours, lightest at the top, and a footer.
STATS_WIDTH, STATS_HEIGHT = 960, 640
STATS_BANNER_HEIGHT = 270
# The torn edge the backdrop cuts into the banner's bottom: (x %, y px from
# the card's top), the template's 40px strip at 250px drawn as clip-path.
STATS_TORN_EDGE = ((0, 270), (8, 258), (18, 274), (30, 260), (42, 272), (55, 256),
                   (68, 270), (80, 258), (92, 272), (100, 262))
# The game's name: 46px, shrinking to 30px, then cut with "…".
STATS_NAME_SIZE, STATS_NAME_MIN = 46, 30
# Two rows across 900px with 14px gaps: 1.15fr 1fr 1fr 1fr, then 1fr 1fr 2fr.
STATS_ROW_LEFT, STATS_ROW_WIDTH, STATS_GAP = 30, 900, 14
STATS_ROW1_TOP, STATS_ROW2_TOP = 320, 446
STATS_BIG_HEIGHT, STATS_SMALL_HEIGHT = 104, 82
VOTE_PURPLE, LIKE_GREEN, DISLIKE_RED = "#3D2490", "#8BE04E", "#FF6B6B"
# The like bar's spikes, in px: both ends of the track and of the green are
# cut alike, the achievements track's shape at its 300px size.
VOTE_SPIKE, VOTE_SPIKE_MID = 4.5, 3.6


def vote_bar_clip(width):
    """Two shallow spikes at each end of a `width`-px bar, as clip-path %."""
    edge, mid = VOTE_SPIKE / width * 100, VOTE_SPIKE_MID / width * 100
    return ((edge, 0), (100 - edge, 0), (100, 25), (100 - mid, 50), (100, 75),
            (100 - edge, 100), (edge, 100), (0, 75), (mid, 50), (0, 25))
# The banner picture's sky, light at the top to deep blue at the bottom: the
# picture's own two main colours (grey-blue, brown) fought with the strips.
STATS_BACKDROP_COLORS = ((128, 204, 255), (36, 108, 214))


def stats_icon(name, size):
    return load_icon("stats", name, size)


def stats_columns(fractions):
    """(left, width) of each grid column across the row, in design px."""
    free = STATS_ROW_WIDTH - STATS_GAP * (len(fractions) - 1)
    unit = free / sum(fractions)
    left, columns = STATS_ROW_LEFT, []
    for fraction in fractions:
        columns.append((left, unit * fraction))
        left += unit * fraction + STATS_GAP
    return columns


def stats_banner(thumbnail):
    """The thumbnail across the top, darkening towards its torn bottom edge.
    Without one, the map card's empty-photo sky."""
    width, height = px(STATS_WIDTH), px(STATS_BANNER_HEIGHT)
    if thumbnail is not None:
        banner = cover_crop(thumbnail, width, height)
    else:
        banner = map_backdrop(*NO_THUMBNAIL_PHOTO_COLORS, STATS_WIDTH,
                              STATS_BANNER_HEIGHT)[0].copy()
    banner.alpha_composite(vertical_gradient(width, height, (
        (0.0, (20, 20, 60, 0)), (0.45, (20, 20, 60, 0)), (1.0, (20, 20, 60, 115)),
    )))
    outline = ((0, 0), (100, 0)) + tuple(
        (x, min(y, STATS_BANNER_HEIGHT) / STATS_BANNER_HEIGHT * 100)
        for x, y in reversed(STATS_TORN_EDGE))
    return clip_to(banner, polygon_mask(STATS_WIDTH, STATS_BANNER_HEIGHT, outline))


def draw_live_tag(canvas):
    """The red LIVE tag: a white dot in a faint ring, then LIVE, +3deg."""
    label = Text("LIVE", DISPLAY, 22, stroke=6, stroke_color=rgba("#9E1C22"))
    inner = max(14, label.height)
    width, height = 14 + 14 + 8 + label.width + 18, 6 + inner + 3

    def content(image, draw):
        # The dot's 4px box-shadow ring reaches past its 14px.
        for diameter, color in ((22, (255, 255, 255, 89)), (14, WHITE)):
            def paint(d, k, diameter=diameter):
                d.ellipse((0, 0, diameter * k - 1, diameter * k - 1), fill=255)
            offset = (14 - diameter) / 2
            body = clip_to(solid(diameter, diameter, color),
                           shape_mask(diameter, diameter, paint))
            image.alpha_composite(body, (px(14 + offset),
                                         px(6 + (inner - 14) / 2 + offset)))
        # Luckiest Guy sits high in its box; nudged 3px down like the tags.
        label.draw(draw, 14 + 14 + 8, 6 + (inner - label.height - 3) / 2 + 3)

    body = strip(width, height, rgba("#E8333A"), CLIP_MEDAL, content)
    place(canvas, with_drop_shadow(body, 4), 28, 24, width, height, rotate=3)


def draw_game_name(canvas, name):
    """The purple name strip, from 132px in, its top at 210px, -1.5deg."""
    style = dict(line_height=1, stroke=8, stroke_color=rgba("#5E37B8"), shadow=4)
    room = STATS_WIDTH - 132 - 30 - 32 - 30
    text = (fit_text(name, DISPLAY, STATS_NAME_SIZE, room, min_size=STATS_NAME_MIN, **style)
            or ellipsize(name, DISPLAY, STATS_NAME_MIN, room, **style))
    width, height = 30 + text.width + 32, 10 + text.height + 6
    body = strip(width, height, rgba("#A57CF7"), CLIP_BANNER,
                 lambda image, draw: text.draw(draw, 30, 10))
    # A smaller name keeps the strip's bottom where the full-size one sits.
    top = 210 + (STATS_NAME_SIZE - text.height)
    place(canvas, with_drop_shadow(body, 5), 132, top, width, height, rotate=-1.5)


def draw_stats_strip(canvas, left, top, width, height, icon, value, caption, fill,
                     outline, *, icon_size=40, pad_x=16, caption_size=19, rotate=0,
                     shadow=4):
    """A torn stat strip: icon, then the value over its caption."""
    label = Text(caption, HAND, caption_size, line_height=1.1, stroke=4,
                 stroke_color=rgba(outline))

    def content(image, draw):
        paste_icon(image, stats_icon(icon, icon_size), pad_x, (height - icon_size) / 2)
        text_left = pad_x + icon_size + 12
        text_top = (height - value.height - label.height) / 2
        value.draw(draw, text_left, text_top)
        label.draw(draw, text_left, text_top + value.height)

    body = strip(width, height, rgba(fill), CLIP_STAT, content)
    place(canvas, with_drop_shadow(body, shadow), left, top, width, height, rotate=rotate)


def stats_value(value, outline, room, size=28, min_size=20, stroke=7, shadow=0):
    """A strip's number: full, shrunk, then shortened (10.2M). None is "—"."""
    style = dict(line_height=1, stroke=stroke, stroke_color=rgba(outline), shadow=shadow)
    text = value if isinstance(value, str) else format_count(value)
    fitted = fit_text(text, DISPLAY, size, room, min_size=min_size, **style)
    if fitted is None and isinstance(value, (int, float)):
        fitted = fit_text(compact_count(value), DISPLAY, size, room, min_size=16, **style)
    return fitted or ellipsize(text, DISPLAY, 16, room, **style)


def draw_vote_bar(canvas, left, width, bottom, likes, dislikes):
    """The likes / % liked / dislikes labels over the approval bar.
    Without votes (or when they couldn't be read) the bar is empty."""
    voted = isinstance(likes, int) and isinstance(dislikes, int) and likes + dislikes > 0
    percent = round(likes / (likes + dislikes) * 100) if voted else 0
    labels = (
        Text(f"{format_count(likes)} like{'' if likes == 1 else 's'}" if voted else "", DISPLAY, 17,
             stroke=5, stroke_color=rgba("#3F8F1E")),
        Text(f"{percent}% liked" if voted else "no votes yet", DISPLAY, 22,
             stroke=6, stroke_color=rgba(VOTE_PURPLE), shadow=3),
        Text(f"{format_count(dislikes)} dislike{'' if dislikes == 1 else 's'}" if voted else "", DISPLAY, 17,
             stroke=5, stroke_color=rgba("#C23A2E")),
    )
    # The achievements card's jagged progress bar, the green part liked,
    # its green spiked at both ends like the track.
    bar_height, fill_height = 32, 22
    bar_top = bottom - bar_height
    row_bottom = bar_top - 6
    # justify-content: space-between inside 4px padding, bottoms aligned.
    spare = (width - 8 - sum(t.width for t in labels)) / 2
    x = left + 4
    draw = ImageDraw.Draw(canvas)
    for text in labels:
        text.draw(draw, x, row_bottom - text.height)
        x += text.width + spare

    # Green from the left for the likes, red after it for the dislikes. The
    # red starts under the green's spiked end, so the two touch with the
    # green's spikes pointing into the red. No votes: an empty track.
    inner = width - 10
    if not voted:
        green_width = red_width = 0
    elif dislikes == 0:
        green_width, red_width = inner, 0
    elif likes == 0:
        green_width, red_width = 0, inner
    else:
        green_width = min(inner - 12, max(12, inner * likes / (likes + dislikes)))
        red_width = inner - green_width + VOTE_SPIKE

    def segment(fill_width, color, clip):
        def content(image, draw):
            # The shine: left 6px, right 12px, as the achievements bar's.
            shine_width = fill_width - 6 - 12
            if shine_width > 5:
                shine = clip_to(solid(shine_width, 5, (255, 255, 255, 115)),
                                rounded_mask(shine_width, 5, 2.5))
                image.alpha_composite(shine, (px(6), px(3)))
        return strip(fill_width, fill_height, rgba(color), clip, content)

    def track_content(image, draw):
        if red_width:
            clip = vote_bar_clip(red_width)
            if green_width:
                # Its left end hides under the green: square it off.
                clip = ((0, 0),) + clip[1:6] + ((0, 100),)
            image.alpha_composite(segment(red_width, DISLIKE_RED, clip),
                                  (px(5 + inner - red_width), px(5)))
        if green_width:
            image.alpha_composite(segment(green_width, LIKE_GREEN,
                                          vote_bar_clip(green_width)), (px(5), px(5)))

    bar = strip(width, bar_height, rgba("#5E37B8"), vote_bar_clip(width), track_content)
    place(canvas, with_drop_shadow(bar, 4), left, bar_top, width, bar_height, rotate=-1)


def compose_stats_card(*, name, icon_png=None, thumbnail_png=None, playing=None,
                       visits=None, favourites=None, server_size=None, total_maps=None,
                       public_maps=None, likes=None, dislikes=None, created=None,
                       updated=None):
    thumbnail = open_image(thumbnail_png)
    backdrop, footer_outline = map_backdrop(*STATS_BACKDROP_COLORS, STATS_WIDTH, STATS_HEIGHT)
    canvas = backdrop.copy()
    canvas.alpha_composite(stats_banner(thumbnail))

    draw_live_tag(canvas)
    draw_game_name(canvas, drawable_text(name or "", DISPLAY) or "The game")
    icon = framed_avatar(open_image(icon_png), 120, 6, 24, "#0F1B33", "#2A3B5E")
    place(canvas, with_drop_shadow(icon, 6), 30, 180, 120, 120, rotate=-4)

    # Row one: the big "playing now" strip, centred against three smaller ones.
    (big_left, big_width), *smalls = stats_columns((1.15, 1, 1, 1))
    big_value = stats_value(playing, "#3F8F1E", big_width - 18 - 58 - 12 - 18,
                            size=52, min_size=34, stroke=9, shadow=4)
    draw_stats_strip(canvas, big_left, STATS_ROW1_TOP, big_width, STATS_BIG_HEIGHT,
                     "gamepad", big_value, "playing now", LIKE_GREEN, "#3F8F1E",
                     icon_size=58, pad_x=18, caption_size=21, rotate=-1.5, shadow=5)
    small_top = STATS_ROW1_TOP + (STATS_BIG_HEIGHT - STATS_SMALL_HEIGHT) / 2
    server = f"{format_count(server_size)} players" if server_size else None
    for (left, width), (icon_name, value, caption, fill, outline) in zip(smalls, (
            ("visits", visits, "visits", "#6CC4F4", "#2A78B8"),
            ("favorites", favourites, "favorites", "#FFD64F", "#A87A00"),
            ("server", server, "server size", "#A57CF7", "#5E37B8"))):
        number = stats_value(value, outline, width - 16 - 40 - 12 - 16)
        draw_stats_strip(canvas, left, small_top, width, STATS_SMALL_HEIGHT, icon_name,
                         number, caption, fill, outline)

    # Row two: the map counts and the votes, bottoms aligned.
    columns = stats_columns((1, 1, 2))
    for (left, width), (icon_name, value, caption, fill, outline) in zip(columns, (
            ("total-maps", total_maps, "total maps", "#7FE8C2", "#239372"),
            ("public-maps", public_maps, "public maps", "#FF7A6B", "#C23A2E"))):
        number = stats_value(value, outline, width - 16 - 40 - 12 - 16)
        draw_stats_strip(canvas, left, STATS_ROW2_TOP, width, STATS_SMALL_HEIGHT,
                         icon_name, number, caption, fill, outline)
    vote_left, vote_width = columns[2]
    draw_vote_bar(canvas, vote_left, vote_width, STATS_ROW2_TOP + STATS_SMALL_HEIGHT,
                  likes, dislikes)

    # Relative times would go stale in a picture: the message under the card
    # carries those as Discord timestamps.
    parts = []
    if created is not None:
        parts.append(f"created {format_date(created)}")
    if updated is not None:
        parts.append(f"updated {format_date(updated)}")
    if parts:
        footer = Text(" · ".join(parts), HAND, 21)
        draw_glowing_text(canvas, [(footer, (STATS_WIDTH - footer.width) / 2,
                                    STATS_HEIGHT - 14 - footer.height)], footer_outline)

    return clip_to(canvas, rounded_mask(STATS_WIDTH, STATS_HEIGHT, 24))


def render_stats_card(**fields):
    """The /stats card as PNG bytes.

    `thumbnail_png` fills the banner, over a fixed sky-blue backdrop;
    `icon_png` is the game icon. Numbers may be None when they
    couldn't be read; `created` / `updated` are Unix timestamps or None.
    """
    return png_bytes(compose_stats_card(**fields))


# ---------------------------------------------------------------- tournament map pool card

POOL_WIDTH, POOL_HEIGHT = 960, 680
POOL_SKY = ((0, rgba("#2F7FE0")), (0.62, rgba("#6DB8FA")), (1, rgba("#B4DEFF")))
# The grass hill: an ellipse 1080 x 190 at left -60px, bottom -120px.
POOL_HILL_TOP = POOL_HEIGHT + 120 - 190
# The polaroids: 264px wide, 3 to a row in the 860px between left/right
# 50px, rows centred, gaps 30px 34px, from top 168px. Each is padded
# 8px 8px 7px round a 248 x 146 photo, 6px, then the name (22px at
# line-height 1.15, 2px on top) and the #id (15px at 1.1), 4px in.
POOL_GRID_LEFT, POOL_GRID_TOP, POOL_GRID_WIDTH = 50, 168, 860
POOL_COLUMNS, POOL_GAP_X, POOL_GAP_Y = 3, 34, 30
POOL_SLOT = 264
POOL_PHOTO_WIDTH, POOL_PHOTO_HEIGHT = POOL_SLOT - 16, 146
POOL_SLOT_HEIGHT = 8 + POOL_PHOTO_HEIGHT + 6 + 2 + 22 * 1.15 + 15 * 1.1 + 7
# The .slot:nth-child(5n+k) tilts.
POOL_TILTS = (-2, 1.5, -1.5, 2, -1)
# The title shrinks from 42px to 30px, then loses its tail, to stay this
# far clear of the date tag.
POOL_TITLE_SIZE, POOL_TITLE_MIN, POOL_TITLE_GAP = 42, 30, 16


def pool_backdrop():
    canvas = vertical_gradient(px(POOL_WIDTH), px(POOL_HEIGHT), POOL_SKY)
    height = POOL_HEIGHT - POOL_HILL_TOP

    def paint(draw, k):
        draw.ellipse((-60 * k, 0, (1080 - 60) * k, 190 * k), fill=255)

    hill = solid(POOL_WIDTH, height, rgba("#4F8E3A"))
    hill.putalpha(shape_mask(POOL_WIDTH, height, paint))
    canvas.alpha_composite(hill, (0, px(POOL_HILL_TOP)))
    return canvas


def draw_pool_date(canvas, date):
    """The yellow date tag top-right. Returns its left edge."""
    label = Text(date, DISPLAY, 22, stroke=6, stroke_color=rgba("#A87A00"))
    width, height = 20 + label.width + 20, 6 + label.height + 3
    left = POOL_WIDTH - 30 - width
    body = strip(width, height, rgba("#FFD64F"), CLIP_MEDAL,
                 lambda image, draw: label.draw(draw, 20, 6))
    place(canvas, with_drop_shadow(body, 4), left, 40, width, height, rotate=2)
    return left


def draw_pool_title(canvas, title, max_right):
    """The purple banner with the trophy and the tournament's name."""
    outline = rgba("#5E37B8")
    style = dict(line_height=1, stroke=8, stroke_color=outline, shadow=4)
    room = max_right - 26 - (18 + 54 + 12 + 36)
    text = drawable_text(title or "", DISPLAY) or "Tournament"
    name = (fit_text(text, DISPLAY, POOL_TITLE_SIZE, room, min_size=POOL_TITLE_MIN, **style)
            or ellipsize(text, DISPLAY, POOL_TITLE_MIN, room, **style))
    inner = 54
    width = 18 + 54 + 12 + name.width + 36
    height = 10 + inner + 6

    def content(image, draw):
        paste_icon(image, load_icon("leaderboard", "trophy", 54), 18, 10)
        name.draw(draw, 18 + 54 + 12, 10 + (inner - name.height - 6) / 2 + 6)

    body = strip(width, height, rgba("#A57CF7"), CLIP_BANNER, content)
    place(canvas, with_drop_shadow(body, 5), 26, 26, width, height, rotate=-1.5)


@functools.lru_cache(maxsize=1)
def pool_photo_placeholder():
    """A map with no thumbnail: the empty-photo sky with the map icon."""
    image = map_backdrop(*NO_THUMBNAIL_PHOTO_COLORS, POOL_PHOTO_WIDTH, POOL_PHOTO_HEIGHT)[0].copy()
    icon = 80
    paste_icon(image, map_icon("map-blue", icon),
               (POOL_PHOTO_WIDTH - icon) / 2, (POOL_PHOTO_HEIGHT - icon) / 2)
    return image


# The veto's marks: a torn stamp across the photo, (fill, outline, tilt).
POOL_STAMPS = {
    "banned": ("BANNED", "#FF6B5E", "#8E1F16", -8),
    "picked": ("PICKED", "#8BE04E", "#3E7A1A", -6),
}
BANNED_INK = "#C23A2E"
BANNED_NAME_INK = "#8A86A0"


def pool_stamp(kind):
    word, fill, outline, tilt = POOL_STAMPS[kind]
    label = Text(word, DISPLAY, 34, stroke=8, stroke_color=rgba(outline))
    width, height = 18 + label.width + 18, 8 + label.height + 2
    body = strip(width, height, rgba(fill), CLIP_TAG,
                 lambda image, draw: label.draw(draw, 18, 8))
    return with_drop_shadow(body, 4), width, height, tilt


def pool_polaroid(entry):
    """One map's polaroid. A map with `banned_by` (a name) is greyed out,
    stamped BANNED and says who banned it (`auto` for a timed-out ban); a
    `picked` one is stamped PICKED."""
    banned = entry.get("banned_by") is not None
    paper = clip_to(solid(POOL_SLOT, POOL_SLOT_HEIGHT, rgba("#FFFDF4")),
                    rounded_mask(POOL_SLOT, POOL_SLOT_HEIGHT, 6))
    thumbnail = open_image(entry.get("thumbnail_png"))
    if thumbnail is not None:
        photo = solid(POOL_PHOTO_WIDTH, POOL_PHOTO_HEIGHT, rgba("#2B3F86"))
        photo.alpha_composite(cover_crop(thumbnail, photo.width, photo.height))
    else:
        photo = pool_photo_placeholder().copy()
    if banned:
        grey = photo.convert("L").convert("RGBA")
        photo = Image.blend(grey, Image.new("RGBA", grey.size, rgba("#1A1F3A")), 0.35)
    paper.alpha_composite(clip_to(photo, rounded_mask(POOL_PHOTO_WIDTH, POOL_PHOTO_HEIGHT, 4)),
                          (px(8), px(8)))

    kind = "banned" if banned else "picked" if entry.get("picked") else None
    if kind:
        stamp, width, height, tilt = pool_stamp(kind)
        place(paper, stamp, 8 + (POOL_PHOTO_WIDTH - width) / 2,
              8 + (POOL_PHOTO_HEIGHT - height) / 2, width, height, rotate=tilt)

    ink = rgba(BANNED_NAME_INK if banned else CUP_INK)
    draw = ImageDraw.Draw(paper)
    left, top = 8 + 4, 8 + POOL_PHOTO_HEIGHT + 6 + 2
    room = POOL_PHOTO_WIDTH - 8
    name = drawable_text(entry.get("name") or "", DISPLAY) or "Unknown Map"
    ellipsize(name, DISPLAY, 22, room, line_height=1.15,
              stroke=6, stroke_color=ink).draw(draw, left, top)
    if banned:
        who = drawable_text(entry["banned_by"], HAND) or "someone"
        detail = f"banned by {who}" + (" · timed out" if entry.get("auto") else "")
        ellipsize(detail, HAND, 15, room, line_height=1.1,
                  fill=rgba(BANNED_INK)).draw(draw, left, top + 22 * 1.15)
    else:
        Text(f"#{entry.get('id', '?')}", HAND, 15, line_height=1.1,
             fill=ink).draw(draw, left, top + 22 * 1.15)
    return paper


def compose_tournament_pool_card(*, name, date="", maps=(), subtitle=None):
    canvas = pool_backdrop()
    date_left = draw_pool_date(canvas, date) if date else POOL_WIDTH - 30
    draw_pool_title(canvas, name, date_left - POOL_TITLE_GAP)
    maps = list(maps)
    count = len(maps)
    if subtitle is None:
        subtitle = f"Map pool · {count} map{'' if count == 1 else 's'}"
    text = shrink_to_fit(subtitle, HAND, 26, POOL_WIDTH - 2 * 44, min_size=16)
    draw_glowing_text(canvas, [(text, 44, 110)], rgba("#2160B8"))

    for row_start in range(0, count, POOL_COLUMNS):
        row = maps[row_start:row_start + POOL_COLUMNS]
        row_width = len(row) * POOL_SLOT + (len(row) - 1) * POOL_GAP_X
        left = POOL_GRID_LEFT + (POOL_GRID_WIDTH - row_width) / 2
        top = POOL_GRID_TOP + row_start // POOL_COLUMNS * (POOL_SLOT_HEIGHT + POOL_GAP_Y)
        for offset, entry in enumerate(row):
            index = row_start + offset
            place(canvas, with_drop_shadow(pool_polaroid(entry), 7),
                  left + offset * (POOL_SLOT + POOL_GAP_X), top, POOL_SLOT, POOL_SLOT_HEIGHT,
                  rotate=POOL_TILTS[index % len(POOL_TILTS)])

    return clip_to(canvas, rounded_mask(POOL_WIDTH, POOL_HEIGHT, 24))


def render_tournament_pool_card(**fields):
    """A tournament's map pool as PNG bytes.

    `name` is the tournament's, on the banner; `date` the text on the tag
    top-right (left off when empty). `maps` is the pool in order (5, laid
    out 3 + 2), each a dict: id, name, thumbnail_png (bytes, or None for
    the empty-photo sky), and in a veto banned_by (the banner's name) with
    auto (timed out), or picked for the map left standing. `subtitle`
    replaces "Map pool · 5 maps".
    """
    return png_bytes(compose_tournament_pool_card(**fields))


# ---------------------------------------------------------------- sync card

# 960px wide, 460px tall with one row of achievements and taller with more:
# the profile card's background (player_backdrop), the purple "Profile synced" banner, the
# Discord and Roblox accounts joined by a link badge, then what the sync
# unlocked (and took away) in the badges card's grid, or a teal "Already up
# to date" strip.
SYNC_WIDTH, SYNC_MIN_HEIGHT = 960, 460
SYNC_LINK_TOP, SYNC_SECTION_TOP = 132, 252
SYNC_AVATAR = 92
SYNC_NAME_SIZE, SYNC_NAME_MIN, SYNC_NAME_ROOM = 26, 20, 250
# Two rows a section; past that the last cell says how many more.
SYNC_MAX_ROWS = 2
SYNC_SIDES = {
    # label, strip fill, strip outline, avatar corner radius, empty fill
    "discord": ("Discord", "#7C86F7", "#3B44B0", SYNC_AVATAR / 2, "#2A2F4A"),
    "roblox": ("Roblox", "#FFA851", "#C4610F", 22, "#CFE8FF"),
}


def draw_sync_title(canvas):
    """The purple banner, centred 24px down at -1.5deg: the sync icon and
    "Profile synced" at 42px."""
    title = Text("Profile synced", DISPLAY, 42, line_height=1, stroke=8,
                 stroke_color=rgba("#5E37B8"), shadow=4)
    width, height = 18 + 48 + 12 + title.width + 36, 10 + 48 + 6

    def content(image, draw):
        paste_icon(image, load_icon("sync", "sync", 48), 18, 10)
        title.draw(draw, 18 + 48 + 12, 10 + (48 - title.height - 6) / 2 + 6)

    body = strip(width, height, rgba("#A57CF7"), CLIP_BANNER, content)
    place(canvas, with_drop_shadow(body, 5), (SYNC_WIDTH - width) / 2, 24, width, height,
          rotate=-1.5)


def sync_name_label(side, name, effect=None):
    """The account's name for its strip: 26px, shrunk to 20px and then cut
    with "…" to stay within SYNC_NAME_ROOM; in the username effect's font
    when it has one, as the versus card's names are."""
    outline = SYNC_SIDES[side][2]
    style = dict(stroke=6, stroke_color=rgba(outline))
    text = drawable_text(name or "", DISPLAY) or "Unknown"
    if side == "discord":
        text = "@" + text
    face = (effect or {}).get("font") or DISPLAY
    if face != DISPLAY:
        label = fit_name_in_face(text, face, SYNC_NAME_ROOM, style, size=SYNC_NAME_SIZE,
                                 min_size=SYNC_NAME_MIN - 4)
        if label is not None:
            return label
    return (fit_text(text, DISPLAY, SYNC_NAME_SIZE, SYNC_NAME_ROOM, min_size=SYNC_NAME_MIN,
                     **style)
            or ellipsize(text, DISPLAY, SYNC_NAME_MIN, SYNC_NAME_ROOM, **style))


def sync_name_strip(side, label, with_text=True):
    """The name on its coloured strip, padded 6px 20px 3px. Without the
    text (it animates on top), the strip alone at its size."""
    fill = SYNC_SIDES[side][1]
    width, height = 20 + label.width + 20, 6 + label.height + 3
    body = strip(width, height, rgba(fill), CLIP_STAT,
                 (lambda image, draw: label.draw(draw, 20, 6)) if with_text else None)
    return body, width, height


def sync_account(side, name, avatar_png, text_outline, effect=None):
    """One account as a layer padded 12px all round: the avatar, and on its
    inner side the "Discord"/"Roblox" label over the name strip. Returns
    the layer, the unpadded width and height, and with an `effect` the
    name left off the strip, as (name, its top-left on the strip, the
    strip's box on the layer as (left, top, width, height, tilt))."""
    label_text, _, _, radius, empty = SYNC_SIDES[side]
    label = Text(label_text, HAND, 19, line_height=1)
    name_label = sync_name_label(side, name, effect)
    body, strip_width, strip_height = sync_name_strip(side, name_label, with_text=not effect)
    column_width = max(label.width, strip_width + 6)
    column_height = label.height + 4 + strip_height
    width = SYNC_AVATAR + 12 + column_width
    height = max(SYNC_AVATAR, column_height)
    pad = 12
    layer = Image.new("RGBA", (px(width + 2 * pad), px(height + 2 * pad)), (0, 0, 0, 0))
    avatar = framed_avatar(open_image(avatar_png), SYNC_AVATAR, 6, radius, empty, "#4F78B0")
    avatar_left = pad if side == "discord" else pad + width - SYNC_AVATAR
    place(layer, with_drop_shadow(avatar, 6), avatar_left, pad + (height - SYNC_AVATAR) / 2,
          SYNC_AVATAR, SYNC_AVATAR, rotate=-4 if side == "discord" else 4)
    # Discord's column follows its avatar, left-aligned; Roblox's comes
    # before its own, right-aligned.
    column_left = pad + SYNC_AVATAR + 12 if side == "discord" else pad
    column_top = pad + (height - column_height) / 2

    def align(item_width):
        return column_left if side == "discord" else column_left + column_width - item_width

    draw = ImageDraw.Draw(layer)
    # text-shadow: 0 2px 0, in the backdrop's outline colour.
    draw.text((px(align(label.width)), px(column_top + label.baseline + 2)), label.text,
              font=label.font, fill=text_outline, anchor="ls")
    label.draw(draw, align(label.width), column_top)
    strip_box = (align(strip_width), column_top + label.height + 4, strip_width, strip_height,
                 -1.5 if side == "discord" else 1.5)
    place(layer, with_drop_shadow(body, 4), *strip_box[:4], rotate=strip_box[4])
    spec = (name_label, (20, 6), strip_box) if effect else None
    return layer, width, height, spec


def draw_link_badge(canvas, left, top):
    """The 64px white disc in a 4px purple ring with the chain link, -10deg."""
    pad = 12
    size = 64 + 2 * pad
    layer = Image.new("RGBA", (px(size), px(size)), (0, 0, 0, 0))

    def disc(diameter, color, dy=0):
        def paint(draw, k):
            draw.ellipse((0, 0, diameter * k - 1, diameter * k - 1), fill=255)
        offset = (size - diameter) / 2
        body = clip_to(solid(diameter, diameter, color), shape_mask(diameter, diameter, paint))
        layer.alpha_composite(body, (px(offset), px(offset + dy)))

    disc(72, rgba("#5E37B8"))
    disc(64, SHADOW, dy=5)
    disc(64, WHITE)
    paste_icon(layer, load_icon("sync", "link", 40), (size - 40) / 2, (size - 40) / 2)
    place(canvas, layer, left - pad, top - pad, size, size, rotate=-10)


def draw_sync_accounts(canvas, discord, roblox, text_outline, effect=None):
    """Both accounts and the link badge between them, centred 132px down,
    22px apart. With the Roblox name's `effect`, returns an AnimatedName
    spec for it (the name is left off the card); else None."""
    left_layer, left_width, left_height, _ = sync_account("discord", *discord, text_outline)
    right_layer, right_width, right_height, spec = sync_account("roblox", *roblox,
                                                                text_outline, effect)
    total = left_width + 22 + 64 + 22 + right_width
    row_height = max(left_height, right_height, 64)
    x = (SYNC_WIDTH - total) / 2
    pad = 12
    canvas.alpha_composite(left_layer, (px(x - pad), px(
        SYNC_LINK_TOP + (row_height - left_height) / 2 - pad)))
    draw_link_badge(canvas, x + left_width + 22, SYNC_LINK_TOP + (row_height - 64) / 2)
    # Snapped to output pixels, so the name's patch lines up with the strip.
    right_at = (px(x + left_width + 22 + 64 + 22 - pad),
                px(SYNC_LINK_TOP + (row_height - right_height) / 2 - pad))
    canvas.alpha_composite(right_layer, right_at)
    if spec is None:
        return None
    name, at, (left, top, width, height, tilt) = spec
    left += right_at[0] / SCALE
    top += right_at[1] / SCALE
    return dict(name=name, at=at, effect=effect, outline=rgba(SYNC_SIDES["roblox"][2]),
                rotate=tilt, to_canvas=functools.partial(
                    _sync_strip_to_canvas, left, top, width, height, tilt))


def _sync_strip_to_canvas(left, top, width, height, tilt, x, y):
    return turn_point(x, y, left, top, width, height, tilt)


def draw_more_item(canvas, count, left, top, earned):
    """The cell standing in for the items past the last row: a round tile
    saying +N, "more" under it."""
    tile_left = left + (BADGE_CELL - BADGE_TILE) / 2
    canvas.alpha_composite(badge_outline("circle", not earned, WHITE),
                           (px(tile_left), px(top)))
    size = 72
    style = dict(line_height=1, stroke=6, stroke_color=rgba("#5E37B8"))
    tile = solid(size, size, rgba("#A57CF7") if earned else (200, 214, 232, 128))
    mark = (fit_text(f"+{count}", DISPLAY, 30, size - 12, min_size=16, **style)
            or Text(f"+{count}", DISPLAY, 16, **style))
    mark.draw(ImageDraw.Draw(tile), (size - mark.width) / 2, (size - mark.height) / 2 + 2)
    canvas.alpha_composite(clip_to(tile, rounded_mask(size, size, size / 2)),
                           (px(tile_left + 8), px(top + 8)))
    name = Text("more", HAND, BADGE_NAME_SIZE, line_height=BADGE_NAME_LINE, stroke=4,
                stroke_color=rgba("#3D2490"))
    name.draw(ImageDraw.Draw(canvas), left + (BADGE_CELL - name.width) / 2,
              top + BADGE_TILE + 4)


def sync_rows(items):
    """The section's cells in rows of the badges grid's 8: at most
    SYNC_MAX_ROWS, the last cell turning into ("more", N) when they don't
    all fit."""
    room = BADGE_COLUMNS * SYNC_MAX_ROWS
    cells = list(items)
    if len(cells) > room:
        cells = cells[:room - 1] + [("more", len(cells) - (room - 1))]
    return [cells[start:start + BADGE_COLUMNS] for start in range(0, len(cells), BADGE_COLUMNS)]


def sync_row_height(row):
    return badge_row_height([cell for cell in row if isinstance(cell, dict)] or [{}])


def sync_section_height(items):
    rows = sync_rows(items)
    return 24 + 10 + sum(map(sync_row_height, rows)) + BADGE_GAP_Y * (len(rows) - 1)


def draw_sync_section(canvas, label, items, top, earned, text_outline):
    """A label and its items in the badges card's grid, each row centred.
    Returns the bottom."""
    text = Text(label, HAND, 24, line_height=1)
    draw_glowing_text(canvas, [(text, (SYNC_WIDTH - text.width) / 2, top)], text_outline)
    top += 24 + 10
    for row in sync_rows(items):
        width = len(row) * BADGE_CELL + (len(row) - 1) * BADGE_GAP_X
        left = (SYNC_WIDTH - width) / 2
        for column, cell in enumerate(row):
            x = left + column * (BADGE_CELL + BADGE_GAP_X)
            if isinstance(cell, tuple):
                draw_more_item(canvas, cell[1], x, top, earned)
            else:
                draw_badge_item(canvas, dict(cell, earned=earned), x, top)
        top += sync_row_height(row) + BADGE_GAP_Y
    return top - BADGE_GAP_Y


def draw_up_to_date(canvas):
    """The teal strip 300px down: check, "Already up to date", "· nothing
    changed"."""
    outline = rgba("#239372")
    title = Text("Already up to date", DISPLAY, 26, stroke=6, stroke_color=outline)
    note = Text("· nothing changed", HAND, 20, stroke=4, stroke_color=outline)
    width = 16 + 40 + 12 + title.width + 12 + note.width + 26
    height = 8 + 40 + 6

    def content(image, draw):
        paste_icon(image, load_icon("sync", "check", 40), 16, 8)
        title.draw(draw, 16 + 40 + 12, 8 + (40 - title.height - 4) / 2 + 4)
        note.draw(draw, 16 + 40 + 12 + title.width + 12, 8 + (40 - note.height) / 2 + 2)

    body = strip(width, height, rgba("#7FE8C2"), CLIP_STAT, content)
    place(canvas, with_drop_shadow(body, 4), (SYNC_WIDTH - width) / 2, 300, width, height,
          rotate=-1)


def achievements_label(count, verb):
    return f"{count} achievement{'' if count == 1 else 's'} {verb}"


def compose_sync_card(*, discord_name, discord_avatar_png=None, roblox_name,
                      roblox_avatar_png=None, background_png=None, unlocked=(), removed=(),
                      effect=None):
    """The card, and the Roblox name's AnimatedName spec when it has an
    effect (else None)."""
    sections = [(achievements_label(len(items), verb), items, earned)
                for items, verb, earned in ((unlocked, "unlocked", True),
                                            (removed, "removed", False)) if items]
    bottom = (SYNC_SECTION_TOP + sum(sync_section_height(items) for _, items, _ in sections)
              + 16 * max(0, len(sections) - 1))
    # Past one row the card grows to fit the grid.
    height = max(SYNC_MIN_HEIGHT, round(bottom + 32))
    # The Roblox player's profile background, as their profile card has it.
    canvas, text_outline = player_backdrop(roblox_name, open_image(roblox_avatar_png),
                                           open_image(background_png), SYNC_WIDTH, height)
    draw_sync_title(canvas)
    spec = draw_sync_accounts(canvas, (discord_name, discord_avatar_png),
                              (roblox_name, roblox_avatar_png), text_outline, effect)
    if not sections:
        draw_up_to_date(canvas)
    top = SYNC_SECTION_TOP
    for label, items, earned in sections:
        top = draw_sync_section(canvas, label, items, top, earned, text_outline) + 16
    return clip_to(canvas, rounded_mask(SYNC_WIDTH, height, 24)), spec


def render_sync_card(**fields):
    """/sync's outcome as (image bytes, extension): a PNG, or with an
    `effect` (the Roblox player's username effect, a username_effects
    effect) playing on their name, a half-size animated WebP as the other
    cards' are.

    `discord_name` / `discord_avatar_png` and `roblox_name` /
    `roblox_avatar_png` are the linked accounts (avatars as bytes, or None
    for a question mark). `background_png` is the Roblox player's profile
    background (their chosen map's thumbnail); without it the backdrop is
    their avatar's colours, as on the profile card. `unlocked` and `removed` are the achievements the
    sync granted and took away, as the badges card's items: name, icon_png,
    circle (a round badge, or a square map) and color (the placeholder's
    when there's no icon). With neither, it says it's already up to date.
    """
    if not fields.get("effect"):
        return png_bytes(compose_sync_card(**fields)[0]), "png"
    with ANIMATION_LOCK:
        card, spec = compose_sync_card(**fields)
        frames_count, delay, cycles = plan_loop(spec["effect"])
        name = AnimatedName(card, spec["name"], spec["at"], spec["effect"], cycles,
                            outline=spec["outline"], stroke_scale=SYNC_NAME_SIZE / NAME_SIZE,
                            to_canvas=spec["to_canvas"], rotate=spec["rotate"],
                            keep_outline=True)
        still = card.resize((card.width // 2, card.height // 2), Image.LANCZOS)
        del card

        def draw_frame(index, image):
            image.paste(name.patch(index / frames_count), name.at)

        return encode_lazy_animation(still, frames_count, draw_frame, delay), "webp"


# ---------------------------------------------------------------- bracket card

# The 8-player template, generalised: the pool card's sky and hill, the
# purple banner with the tournament's name, "Bracket · N players" under it,
# the date on a yellow tag, then one column per round, each match two strips
# 36px tall, 4px apart, joined to the next round by purple lines. The
# card grows to fit up to four rounds of eight matches; bigger brackets are
# drawn a section at a time (see render_bracket_card).
BRACKET_MIN_WIDTH, BRACKET_MIN_HEIGHT = 960, 640
BRACKET_LEFT, BRACKET_LABEL_TOP, BRACKET_TOP = 28, 160, 198
BRACKET_STRIP, BRACKET_STRIP_GAP = 36, 4
BRACKET_MATCH = 2 * BRACKET_STRIP + BRACKET_STRIP_GAP
# First-column matches 110px apart (34px between them).
BRACKET_PITCH = 110
BRACKET_FIRST_WIDTH, BRACKET_WIDTH = 214, 206
# Between columns: 48px after the first, 52px after the others, 36px to the
# champion.
BRACKET_GAP_FIRST, BRACKET_GAP, BRACKET_GAP_CHAMPION = 48, 52, 36
BRACKET_CHAMPION_WIDTH = 150
BRACKET_INK = "#3D2490"
# A decided match's winner strip, by how far its round is from the final:
# (fill, outline). The final is gold, the semifinals orange, the
# quarterfinals blue, as the template; earlier rounds purple, then green.
BRACKET_TIERS = (("#FFD64F", "#A87A00"), ("#FFA851", "#C4610F"), ("#6CC4F4", "#2A78B8"),
                 ("#A57CF7", "#5E37B8"), ("#8BE04E", "#3E8A1E"))
BRACKET_FADED_FILL = (255, 255, 255, 71)
BRACKET_FADED_TEXT, BRACKET_FADED_OUTLINE = "#E4EEFF", "#4F78B0"
CLIP_BRACKET_STRIP = ((3, 0), (97, 0), (100, 22), (97, 50), (100, 78), (97, 100),
                      (3, 100), (0, 78), (3, 50), (0, 22))


def bracket_backdrop(width, height):
    """The sky gradient under the profile card's staggered dots, in the
    text's deep blue."""
    canvas = vertical_gradient(px(width), px(height), POOL_SKY)
    canvas.alpha_composite(dot_pattern(px(width), px(height), rgba("#2160B8", 56)))
    return canvas


def draw_bracket_header(canvas, width, title, subtitle, date):
    """The banner (trophy and name, 42px shrunk to 30px), the subtitle
    under it and the date tag top-right."""
    date_left = width - 30
    if date:
        label = Text(date, DISPLAY, 22, stroke=6, stroke_color=rgba("#A87A00"))
        tag_width, tag_height = 20 + label.width + 20, 6 + label.height + 3
        date_left = width - 30 - tag_width
        body = strip(tag_width, tag_height, rgba("#FFD64F"), CLIP_MEDAL,
                     lambda image, draw: label.draw(draw, 20, 6))
        place(canvas, with_drop_shadow(body, 4), date_left, 38, tag_width, tag_height,
              rotate=2)

    outline = rgba("#5E37B8")
    style = dict(line_height=1, stroke=8, stroke_color=outline, shadow=4)
    room = date_left - 30 - 26 - (18 + 54 + 12 + 36)
    text = drawable_text(title or "", DISPLAY) or "Tournament"
    name = (fit_text(text, DISPLAY, 42, room, min_size=30, **style)
            or ellipsize(text, DISPLAY, 30, room, **style))
    banner_width, banner_height = 18 + 54 + 12 + name.width + 36, 10 + 54 + 6

    def content(image, draw):
        paste_icon(image, profile_icon("trophy", 54), 18, 10)
        name.draw(draw, 18 + 54 + 12, 10 + (54 - name.height - 6) / 2 + 6)

    body = strip(banner_width, banner_height, rgba("#A57CF7"), CLIP_BANNER, content)
    place(canvas, with_drop_shadow(body, 5), 26, 24, banner_width, banner_height,
          rotate=-1.5)
    if subtitle:
        line = shrink_to_fit(subtitle, HAND, 24, width - 2 * 44, min_size=16)
        draw_glowing_text(canvas, [(line, 44, 106)], rgba("#2160B8"))


def draw_column_label(canvas, text, left, width):
    label = shrink_to_fit(text, HAND, 24, width + 20, min_size=16)
    draw_glowing_text(canvas, [(label, left + (width - label.width) / 2, BRACKET_LABEL_TOP)],
                      rgba("#2160B8"))


@functools.lru_cache(maxsize=256)
def bracket_name(name, room, outline, faded):
    style = dict(stroke=5, stroke_color=rgba(outline),
                 fill=rgba(BRACKET_FADED_TEXT) if faded else WHITE)
    text = drawable_text(name or "", DISPLAY) or "?"
    return ellipsize(text, DISPLAY, 16, room, **style)


def bracket_strip(slot, width, tier):
    """One player's strip, as (layer padded 12px for its shadow, or the
    bare strip when faded). A winner is bright in the round's colours with
    the score on a dark box and a crown; anyone else (a loser, or both
    while the match is unplayed) is faded."""
    slot = slot or {}
    won = bool(slot.get("win"))
    fill, outline = BRACKET_TIERS[min(tier, len(BRACKET_TIERS) - 1)]
    score = str(slot.get("score") or "")
    crown = 24 if won else 0
    # padding 0 8px 0 12px (0 6px faded), 6px gaps, the 30px score box.
    right = 8 if won else 6
    room = width - 12 - right - 30 - 6 - (crown + 6 if crown else 0)
    name = bracket_name(slot.get("name") or "TBD", room,
                        outline if won else BRACKET_FADED_OUTLINE, not won)

    def content(image, draw):
        name.draw(draw, 12, (BRACKET_STRIP - name.height - 3) / 2 + 3)
        box_left = width - right - (crown + 6 if crown else 0) - 30
        box_top = (BRACKET_STRIP - 26) / 2
        box_fill = rgba(outline) if won else (79, 120, 176, 89)
        box = clip_to(solid(30, 26, box_fill), rounded_mask(30, 26, 6))
        image.alpha_composite(box, (px(box_left), px(box_top)))
        if score:
            style = (dict(fill=WHITE) if won else
                     dict(fill=rgba(BRACKET_FADED_TEXT), stroke=5,
                          stroke_color=rgba(BRACKET_FADED_OUTLINE)))
            number = (fit_text(score, DISPLAY, 17, 28, min_size=11, line_height=1, **style)
                      or Text(score[:2], DISPLAY, 11, line_height=1, **style))
            number.draw(draw, box_left + (30 - number.width) / 2,
                        box_top + (26 - number.height - 3) / 2 + 3)
        if crown:
            paste_icon(image, profile_icon("crown", crown), width - right - crown,
                       (BRACKET_STRIP - crown) / 2)

    body = strip(width, BRACKET_STRIP, rgba(fill) if won else BRACKET_FADED_FILL,
                 CLIP_BRACKET_STRIP, content)
    return with_drop_shadow(body, 3) if won else body


def draw_bracket_match(canvas, match, left, top, width, tier):
    """A match's two strips, the top player's at `top`."""
    for index, key in enumerate(("a", "b")):
        layer = bracket_strip(match.get(key), width, tier)
        y = top + index * (BRACKET_STRIP + BRACKET_STRIP_GAP)
        if layer.width > px(width):
            place(canvas, layer, left, y, width, BRACKET_STRIP)
        else:
            canvas.alpha_composite(layer, (px(left), px(y)))


def bracket_line(canvas, left, top, width, height):
    """A connector: a 4px purple bar, rounded, in a 2px white ring at 60%."""
    ring = clip_to(solid(width + 4, height + 4, (255, 255, 255, 153)),
                   rounded_mask(width + 4, height + 4, 5))
    canvas.alpha_composite(ring, (px(left - 2), px(top - 2)))
    bar = clip_to(solid(width, height, rgba(BRACKET_INK)), rounded_mask(width, height, 3))
    canvas.alpha_composite(bar, (px(left), px(top)))


def draw_connectors(canvas, child_x, child_centres, parent_x, parent_centres):
    """Lines from one column's matches to the next one's: two children
    meet at an elbow 4px before halfway, one goes straight across. A
    missing (bye) child, whose centre is None, gets no line."""
    gap = parent_x - child_x
    elbow = child_x + gap / 2 - 2
    pairs = len(child_centres) // len(parent_centres)
    for index, parent in enumerate(parent_centres):
        children = child_centres[index * pairs:(index + 1) * pairs]
        drawn = [c for c in children if c is not None]
        if parent is None or not drawn:
            continue
        if pairs == 1:
            bracket_line(canvas, child_x, drawn[0] - 2, gap, 4)
            continue
        for centre in drawn:
            bracket_line(canvas, child_x, centre - 2, elbow + 4 - child_x, 4)
        low, high = min(drawn + [parent]), max(drawn + [parent])
        bracket_line(canvas, elbow, low - 2, 4, high - low + 4)
        bracket_line(canvas, elbow + 2, parent - 2, parent_x - elbow - 2, 4)


def column_centres(columns, connected):
    """Each column's match centres: the first spaced BRACKET_PITCH apart; in
    a connected bracket each later match centred on the ones feeding it
    (one feeding straight across, two meeting halfway), else stacked from
    the top like the first. A hidden (None) match keeps its place."""
    centres = []
    for index, column in enumerate(columns):
        count = len(column["matches"])
        stacked = [BRACKET_TOP + BRACKET_MATCH / 2 + i * BRACKET_PITCH for i in range(count)]
        if index == 0 or not connected:
            centres.append(stacked)
            continue
        previous = centres[-1]
        pairs = max(1, len(previous) // max(1, count))
        centres.append([sum(previous[i * pairs:(i + 1) * pairs]) / pairs
                        if len(previous) >= count * pairs else stacked[i]
                        for i in range(count)])
    return centres


def dashed_rounded_box(size, radius, border, color, fill, dash=12, gap=8):
    """The champion's empty spot: a rounded square with a dashed border."""
    box = clip_to(solid(size, size, fill), rounded_mask(size, size, radius))
    ring = Image.new("L", (px(size), px(size)), 0)
    outer = rounded_mask(size, size, radius)
    inner = rounded_mask(size - 2 * border, size - 2 * border, radius - border)
    ring.paste(outer)
    hole = Image.new("L", ring.size, 0)
    hole.paste(inner, (px(border), px(border)))
    ring = ImageChops.subtract(ring, hole)
    # Dashes along the straight edges; the corners stay whole.
    dashes = Image.new("L", ring.size, 0)
    draw = ImageDraw.Draw(dashes)
    straight = size - 2 * radius
    count = max(1, round((straight + gap) / (dash + gap)))
    step = (straight + gap) / count
    for i in range(count):
        a = radius + i * step
        b = a + step - gap
        draw.rectangle((px(a), 0, px(b), px(size)), fill=255)
        draw.rectangle((0, px(a), px(size), px(b)), fill=255)
    corners = Image.new("L", ring.size, 0)
    corner_draw = ImageDraw.Draw(corners)
    for x, y in ((0, 0), (size - radius, 0), (0, size - radius), (size - radius, size - radius)):
        corner_draw.rectangle((px(x), px(y), px(x + radius), px(y + radius)), fill=255)
    pattern = ImageChops.lighter(dashes, corners)
    # A dash along one edge also crosses the opposite one: both are wanted.
    ring = ImageChops.multiply(ring, pattern)
    layer = solid(size, size, color)
    layer.putalpha(ring.point(lambda a: a * color[3] // 255))
    box.alpha_composite(layer)
    return box


def draw_champion(canvas, champion, left, centre):
    """The champion column centred on the final: their avatar in a white
    frame with a crown and a trophy, their name on a gold strip; or, before
    the final's decided, a dashed spot with a faded trophy and "TBD".
    Returns the name's AnimatedName spec when it plays an effect (it's
    left off the strip), else None."""
    top = centre - 58
    if champion is None:
        box = dashed_rounded_box(116, 24, 5, (255, 255, 255, 217), (255, 255, 255, 46))
        trophy = profile_icon("trophy", 64).copy()
        grey = trophy.convert("L").point(lambda v: min(255, round(v * 1.3)))
        trophy = Image.merge("RGBA", (grey, grey, grey,
                                      trophy.getchannel("A").point(lambda a: a * 6 // 10)))
        box.alpha_composite(trophy, (px(26), px(26)))
        canvas.alpha_composite(box, (px(left + (BRACKET_CHAMPION_WIDTH - 116) / 2), px(top)))
        tbd = Text("TBD", DISPLAY, 20, stroke=5, stroke_color=rgba(BRACKET_FADED_OUTLINE),
                   fill=rgba(BRACKET_FADED_TEXT))
        tbd.draw(ImageDraw.Draw(canvas), left + (BRACKET_CHAMPION_WIDTH - tbd.width) / 2,
                 top + 116 + 10)
        return None

    pad = 40
    size = 116 + 2 * pad
    layer = Image.new("RGBA", (px(size), px(size)), (0, 0, 0, 0))
    avatar = framed_avatar(open_image(champion.get("avatar_png")), 116, 6, 24, "#9ED3FF",
                           "#4F78B0")
    place(layer, with_drop_shadow(avatar, 6), pad, pad, 116, 116)
    place(layer, profile_icon("crown", 56), pad - 20, pad - 28, 56, 56, rotate=-22)
    place(layer, profile_icon("trophy", 56), pad + 116 + 22 - 56, pad + 116 + 18 - 56,
          56, 56, rotate=10)
    place(canvas, layer, left + (BRACKET_CHAMPION_WIDTH - 116) / 2 - pad, top - pad,
          size, size, rotate=4)

    effect = champion.get("effect")
    style = dict(stroke=5, stroke_color=rgba("#A87A00"))
    text = drawable_text(champion.get("name") or "", DISPLAY) or "?"
    name = None
    face = (effect or {}).get("font") or DISPLAY
    if face != DISPLAY:
        name = fit_name_in_face(text, face, 170 - 28, style, size=18, min_size=14)
    if name is None:
        name = ellipsize(text, DISPLAY, 18, 170 - 28, **style)
    width, height = 14 + name.width + 14, 6 + name.height + 3
    # With an effect the name animates on top, so the strip goes on bare.
    body = strip(width, height, rgba("#FFD64F"), CLIP_MEDAL,
                 None if effect else (lambda image, draw: name.draw(draw, 14, 6)))
    name_top = top + 116 + 10
    box = (left + (BRACKET_CHAMPION_WIDTH - width) / 2, name_top, width, height, -2)
    place(canvas, with_drop_shadow(body, 4), *box[:4], rotate=box[4])
    if not effect:
        return None
    return dict(name=name, at=(14, 6), effect=effect, outline=rgba("#A87A00"), rotate=-2,
                to_canvas=functools.partial(_sync_strip_to_canvas, *box))


def compose_bracket_card(*, title, subtitle="", date="", columns=(), champion=False,
                         third_place=None, connected=True):
    columns = [column for column in columns if column.get("matches")]
    widths = [BRACKET_FIRST_WIDTH if index == 0 else BRACKET_WIDTH
              for index in range(len(columns))]
    gaps = [BRACKET_GAP_FIRST if index == 0 else BRACKET_GAP
            for index in range(max(0, len(columns) - 1))]
    content = sum(widths) + sum(gaps)
    if champion is not False:
        content += BRACKET_GAP_CHAMPION + BRACKET_CHAMPION_WIDTH
    # 28px in from the left, 20px from the right; a narrower bracket is
    # centred on the 960px card.
    width = max(BRACKET_MIN_WIDTH, round(content + BRACKET_LEFT + 20))
    left = (BRACKET_LEFT if content + BRACKET_LEFT + 20 >= BRACKET_MIN_WIDTH
            else (width - content) / 2)
    centres = column_centres(columns, connected)
    xs, x = [], left
    for index, column_width in enumerate(widths):
        xs.append(x)
        x += column_width + (gaps[index] if index < len(gaps) else 0)
    bottom = max((max(c) + BRACKET_MATCH / 2 for c in centres if c), default=BRACKET_TOP)

    third_top = None
    if third_place and columns:
        # Under the final: its label 50px below, the match 30px under that.
        third_top = centres[-1][0] + BRACKET_MATCH / 2 + 50
        bottom = max(bottom, third_top + 30 + BRACKET_MATCH)
    if champion is not False and centres:
        bottom = max(bottom, centres[-1][0] + 58 + 10 + 40 + 20)
    # 36px under the last strip, as the template's 640px leaves.
    height = max(BRACKET_MIN_HEIGHT, round(bottom + 36))

    canvas = bracket_backdrop(width, height)
    spec = None
    draw_bracket_header(canvas, width, title, subtitle, date)
    # Each match's centre, None for a hidden one, for the connectors.
    drawn = []
    for index, column in enumerate(columns):
        draw_column_label(canvas, column.get("label") or "", xs[index], widths[index])
        tier = column.get("tier", 0)
        row = []
        for match, centre in zip(column["matches"], centres[index]):
            if match is None:
                row.append(None)
                continue
            draw_bracket_match(canvas, match, xs[index], centre - BRACKET_MATCH / 2,
                               widths[index], tier)
            row.append(centre)
        drawn.append(row)
    if connected:
        for index in range(len(columns) - 1):
            draw_connectors(canvas, xs[index] + widths[index], drawn[index], xs[index + 1],
                            drawn[index + 1])
    if champion is not False and columns:
        champion_left = xs[-1] + widths[-1] + BRACKET_GAP_CHAMPION
        draw_column_label(canvas, "Champion", champion_left, BRACKET_CHAMPION_WIDTH)
        final = drawn[-1][0] if drawn[-1] else centres[-1][0]
        if final is not None:
            bracket_line(canvas, xs[-1] + widths[-1], final - 2, BRACKET_GAP_CHAMPION, 4)
        spec = draw_champion(canvas, champion or None, champion_left, centres[-1][0])
    if third_top is not None:
        label = Text(third_place.get("label") or "3rd place", HAND, 20, line_height=1)
        draw_glowing_text(canvas, [(label, xs[-1] + (widths[-1] - label.width) / 2,
                                    third_top)], rgba("#2160B8"))
        draw_bracket_match(canvas, third_place["match"], xs[-1], third_top + 30, widths[-1],
                           third_place.get("tier", 1))
    return clip_to(canvas, rounded_mask(width, height, 24)), spec


def render_bracket_card(**fields):
    """One page of a tournament bracket as (image bytes, extension): a
    PNG, or a half-size animated WebP when the champion's name plays their
    username effect.

    `title` goes on the banner, `subtitle` under it ("Bracket · 8 players"),
    `date` on the tag top-right (left off when empty). `columns` are the
    rounds left to right, each a dict: label, tier (how far the round is
    from the final: 0 gold, 1 orange, 2 blue, 3 purple, 4+ green, for its
    winners' strips) and matches, top to bottom. A match is a dict with
    `a` (top) and `b`, each a dict name ("TBD" when unknown), score (text;
    "" leaves the box empty) and win; or None for one not drawn (a bye),
    which keeps its place.

    With `connected` (a bracket), each column has half the matches of the
    one before it (or as many) and lines join each to the next; without
    (the losers bracket), every column is just stacked from the top.
    `champion` adds the champion column after the last: a dict (name,
    avatar_png, effect -- a username_effects effect, or None), or None for
    the dashed "TBD" spot; False (the default) leaves it off.
    `third_place` is a dict (label, match, tier) drawn under the last
    column.
    """
    if not (fields.get("champion") or {}).get("effect"):
        return png_bytes(compose_bracket_card(**fields)[0]), "png"
    with ANIMATION_LOCK:
        card, spec = compose_bracket_card(**fields)
        frames_count, delay, cycles = plan_loop(spec["effect"])
        name = AnimatedName(card, spec["name"], spec["at"], spec["effect"], cycles,
                            outline=spec["outline"], stroke_scale=18 / NAME_SIZE,
                            to_canvas=spec["to_canvas"], rotate=spec["rotate"],
                            keep_outline=True)
        still = card.resize((card.width // 2, card.height // 2), Image.LANCZOS)
        del card

        def draw_frame(index, image):
            image.paste(name.patch(index / frames_count), name.at)

        return encode_lazy_animation(still, frames_count, draw_frame, delay), "webp"


# ---------------------------------------------------------------- achievement card

ACHIEVEMENT_WIDTH, ACHIEVEMENT_HEIGHT = 960, 460
# The text column is centred between top 50px and bottom 70px, with 14px gaps.
ACHIEVEMENT_TOP, ACHIEVEMENT_BOTTOM, ACHIEVEMENT_GAP = 50, 390, 14
ACHIEVEMENT_RIGHT = ACHIEVEMENT_WIDTH - 28
# The badge ring's box, and how wide round art is drawn in it: just under
# the solid ring's inner edge, or clear of the dashes.
RING_LEFT, RING_TOP, RING_SIZE = 45, 75, 280
RING_ART, RING_DISC, RING_DISC_LOCKED = 180, 212, 190
# (fill, text outline) per tier, after the colours of the forum's tags.
DIFFICULTY_COLORS = {
    "easy": ("#8BE04E", "#3F8F1E"),
    "medium": ("#FFD64F", "#A87A00"),
    "hard": ("#FF7A6B", "#C23A2E"),
    "insane": ("#6CC4F4", "#2A78B8"),
    "inhumane": ("#A57CF7", "#5E37B8"),
    "how": ("#D9DEE8", "#6A7890"),
}
NO_DIFFICULTY_COLORS = ("#A6B4C8", "#5A6A85")


@functools.lru_cache(maxsize=1)
def sunburst():
    """White 10deg rays every 20deg, 380px across, fading out from 94px to
    188px off the centre (the mask's 35% and 70% of the corner distance)."""
    size = 380

    def paint(draw, k):
        for angle in range(0, 360, 20):
            # CSS conic gradients start at the top, Pillow's angles at 3 o'clock.
            draw.pieslice((0, 0, size * k, size * k), angle - 90, angle - 80, fill=255)

    rays = shape_mask(size, size, paint)
    fade = Image.radial_gradient("L").resize(rays.size, Image.BILINEAR).point(
        lambda v: round(255 * 0.22 * min(1, max(0, (188 - v / 255 * 190) / 94))))
    layer = Image.new("RGBA", rays.size, (255, 255, 255, 0))
    layer.putalpha(ImageChops.multiply(rays, fade))
    return layer


def is_full_disc(icon):
    """Whether badge art fills its circle, rather than being a cut-out
    shape on a transparent background."""
    alpha = icon.getchannel("A")
    cx, cy = (icon.width - 1) / 2, (icon.height - 1) / 2
    return all(
        alpha.getpixel((round(cx + cx * 0.92 * math.cos(math.radians(angle))),
                        round(cy + cy * 0.92 * math.sin(math.radians(angle))))) > 200
        for angle in range(0, 360, 15))


def draw_achievement_ring(canvas, icon, unlocked):
    """The badge art in its ring: solid yellow over a sunburst when
    unlocked, dashed white with greyed art when not."""
    if unlocked:
        place(canvas, sunburst(), -5, 25, 380, 380)
    ring = badge_outline("circle", not unlocked, rgba("#FFD64F") if unlocked else WHITE,
                         RING_SIZE)
    layer = Image.new("RGBA", ring.size, (0, 0, 0, 0))
    disc = icon is None or is_full_disc(icon)
    if disc:
        # Art with its own background: cut round, tucked under the ring.
        size = RING_DISC if unlocked else RING_DISC_LOCKED
        if icon is None:
            art = badge_placeholder(size, True, rgba(BADGE_COLORS[0]), not unlocked)
        else:
            art = badge_icon(icon, size, True, not unlocked)
        inset = (RING_SIZE - size) / 2
        layer.alpha_composite(art, (px(inset), px(inset)))
        layer.alpha_composite(ring)
    else:
        layer.alpha_composite(ring)
        # object-fit: contain.
        scale = px(RING_ART) / max(icon.size)
        art = icon.resize((max(1, round(icon.width * scale)),
                           max(1, round(icon.height * scale))), Image.LANCZOS)
        if unlocked:
            art = with_drop_shadow(art, 5, color=(20, 20, 60, 56))
        else:
            grey = art.convert("L").point(lambda v: min(255, round(v * 1.1)))
            art = Image.merge("RGBA", (grey, grey, grey,
                                       art.getchannel("A").point(lambda a: a // 2)))
        layer.alpha_composite(art, ((layer.width - art.width) // 2,
                                    (layer.height - art.height) // 2))
    place(canvas, layer, RING_LEFT, RING_TOP, RING_SIZE, RING_SIZE, rotate=-3)


def draw_achievement_map(canvas, map_name, thumbnail):
    """The map's photo in a white frame, its name tag over the corner."""
    width, height, border = 340, 210, 7
    frame = clip_to(solid(width, height, WHITE), rounded_mask(width, height, 12))
    inner = (width - 2 * border, height - 2 * border)
    if thumbnail is not None:
        photo = solid(*inner, rgba("#0B0B14"))
        photo.alpha_composite(cover_crop(thumbnail, photo.width, photo.height))
    else:
        photo = map_backdrop(*NO_THUMBNAIL_PHOTO_COLORS, *inner)[0].copy()
        icon = 100
        paste_icon(photo, map_icon("map-blue", icon), (inner[0] - icon) / 2,
                   (inner[1] - icon) / 2)
    frame.alpha_composite(clip_to(photo, rounded_mask(*inner, 5)), (px(border), px(border)))
    place(canvas, with_drop_shadow(frame, 7), 30, 110, width, height, rotate=-3)

    label = Text("Map", HAND, 18, line_height=1, fill=rgba("#1E6E55"))
    text = drawable_text(map_name or "", DISPLAY) or "Unnamed"
    style = dict(stroke=6, stroke_color=rgba("#239372"))
    room = 330 - 18 - label.width - 8 - 18
    name = (fit_text(text, DISPLAY, 26, room, min_size=18, **style)
            or ellipsize(text, DISPLAY, 18, room, **style))
    tag_width, tag_height = 18 + label.width + 8 + name.width + 18, 6 + name.height + 2

    def content(image, draw):
        # align-items: baseline.
        label.draw(draw, 18, 6 + name.baseline - label.baseline)
        name.draw(draw, 18 + label.width + 8, 6)

    body = strip(tag_width, tag_height, rgba("#7FE8C2"), CLIP_STAT, content)
    place(canvas, with_drop_shadow(body, 4), 20, 86, tag_width, tag_height, rotate=-4)


def draw_achievement_player(canvas, username, avatar):
    text = drawable_text(username or "", DISPLAY) or "Unknown"
    name = ellipsize(text, DISPLAY, 22, 240, stroke=6, stroke_color=rgba("#C4610F"))
    width, height = 18 + name.width + 18, 6 + name.height + 2
    body = strip(width, height, rgba("#FFA851"), CLIP_STAT,
                 lambda image, draw: name.draw(draw, 18, 6))
    left = ACHIEVEMENT_RIGHT - 60
    place(canvas, with_drop_shadow(body, 4), left - 10 - width, 24 + (60 - height) / 2,
          width, height, rotate=1.5)
    tile = framed_avatar(avatar, 60, 5, 16, "#CFE8FF", "#4F78B0")
    place(canvas, with_drop_shadow(tile, 5), left, 24, 60, 60, rotate=4)


def wrap_lines(text, face, size, room, max_lines):
    """The text wrapped at spaces, the last line cut short if it runs over."""
    font = load_font(face, size)
    lines = []
    for word in text.split():
        joined = f"{lines[-1]} {word}" if lines else word
        if lines and font.getlength(joined) / SCALE <= room:
            lines[-1] = joined
        else:
            lines.append(word)
    if len(lines) > max_lines:
        lines[max_lines - 1:] = [" ".join(lines[max_lines - 1:])]
    return [_cut(line, font, room) for line in lines]


def draw_achievement_progress(canvas, left, top, current, goal, ink):
    """"Progress", "312 / 500" and the bar under them: 470 x 62."""
    width, bar_height, fill_height = 470, 34, 24
    outline = rgba("#5E37B8")
    draw = ImageDraw.Draw(canvas)
    style = dict(line_height=1, stroke=6, stroke_color=outline)
    big = Text(format_count(current), DISPLAY, 24, **style)
    small = Text(f" / {format_count(goal)}", DISPLAY, 18, **style)
    label = Text("Progress", HAND, 20, line_height=1, stroke=4, stroke_color=ink)
    draw_glowing_text(canvas, [(label, left, top + big.baseline - label.baseline)], ink)
    small.draw(draw, left + width - small.width, top + big.baseline - small.baseline)
    big.draw(draw, left + width - small.width - big.width, top)

    # Rounded down, so it only says 100% once it is.
    percent = max(0, min(100, 100 * current // goal)) if goal else 0
    fill_width = min(width - 10, width * percent / 100)
    tag = Text(f"{percent}%", DISPLAY, 16, stroke=5, stroke_color=rgba("#3F8F1E"))

    def fill_content(image, tag_draw):
        shine_width = fill_width - 18
        if shine_width > 5:
            shine = clip_to(solid(shine_width, 5, (255, 255, 255, 115)),
                            rounded_mask(shine_width, 5, 2.5))
            image.alpha_composite(shine, (px(6), px(3)))
        # Under about 12% the label doesn't fit in the fill.
        if fill_width >= tag.width + 24:
            tag.draw(tag_draw, fill_width - 12 - tag.width,
                     (fill_height - tag.height - 3) / 2 + 3)

    def track_content(image, _):
        if fill_width >= 4:
            image.alpha_composite(strip(fill_width, fill_height, rgba("#8BE04E"),
                                        CLIP_BAR_FILL, fill_content), (px(5), px(5)))

    bar = strip(width, bar_height, outline, CLIP_BAR, track_content)
    place(canvas, with_drop_shadow(bar, 4), left, top + 24 + 4, width, bar_height, rotate=-0.8)


def achievement_stats(stats, room, ink):
    """The strips' (caption, value, fill) Texts, sized down together until
    the row fits the column."""
    for size in range(25, 13, -1):
        laid_out = [
            (Text(caption, HAND, 18, line_height=1, stroke=4, stroke_color=ink),
             Text(value, DISPLAY, size, stroke=6, stroke_color=rgba(dark)), fill)
            for caption, value, fill, dark in stats]
        widths = [max(6 + caption.width, 40 + value.width) for caption, value, _ in laid_out]
        if sum(widths) + 14 * (len(widths) - 1) <= room:
            break
    return laid_out, widths


def draw_achievement_stats(canvas, left, top, laid_out, widths):
    pad = 12
    for index, ((caption, value, fill), width) in enumerate(zip(laid_out, widths)):
        strip_height = 7 + value.height + 3
        height = 18 + 2 + strip_height
        layer = Image.new("RGBA", (px(width + 2 * pad), px(height + 2 * pad)), (0, 0, 0, 0))
        body = strip(width, strip_height, rgba(fill), CLIP_STAT,
                     lambda image, draw: value.draw(draw, (width - value.width) / 2, 7))
        layer.alpha_composite(with_drop_shadow(body, 4, pad=pad), (0, px(20)))
        caption.draw(ImageDraw.Draw(layer), pad + 6, pad)
        place(canvas, layer, left, top, width, height, rotate=(-1.5, 1, -1)[index % 3])
        left += width + 14


def compose_achievement_card(*, username, avatar_png=None, name, description="",
                             category=None, unlocked=True, icon_png=None,
                             unlocked_date=None, progress=None, rarity=None, owners=None,
                             map_name=None, thumbnail_png=None, difficulty=None,
                             completions=None):
    is_map = map_name is not None
    unlocked = unlocked or is_map
    avatar = open_image(avatar_png)
    art = open_image(thumbnail_png if is_map else icon_png)
    # The other cards' gradient, in the map's or badge's colours; the
    # player's when there's no art to take them from.
    canvas, ink = player_backdrop(username, art or avatar, None,
                                  ACHIEVEMENT_WIDTH, ACHIEVEMENT_HEIGHT)
    if is_map:
        draw_achievement_map(canvas, map_name, art)
        tier = (difficulty or "").lower().split()
        fill, dark = DIFFICULTY_COLORS.get(tier[-1] if tier else "", NO_DIFFICULTY_COLORS)
        stats = [("Difficulty", difficulty or "Not set", fill, dark),
                 ("Completions", format_count(completions), "#6CC4F4", "#2A78B8")]
        kicker, progress = "Map achievement", None
    else:
        draw_achievement_ring(canvas, art, unlocked)
        stats = [("Unlocked", unlocked_date or "Yes", "#6CC4F4", "#2A78B8") if unlocked
                 else ("Status", "Locked", "#A6B4C8", "#5A6A85")]
        if rarity:
            stats.append(("Rarity", f"{rarity} of players", "#A57CF7", "#5E37B8"))
        if owners is not None:
            stats.append(("Owners", format_count(owners), "#8BE04E", "#3F8F1E"))
        kicker = f"Achievement · {category}" if category else "Achievement"
        progress = None if unlocked else progress
    draw_achievement_player(canvas, username, avatar)

    left = 404 if is_map else 372
    room = ACHIEVEMENT_RIGHT - left
    label = Text(kicker, HAND, 22, line_height=1, stroke=4, stroke_color=ink)
    fill, dark = ("#FFD64F", "#A87A00") if unlocked else ("#D9DEE8", "#6A7890")
    style = dict(line_height=1, stroke=9, stroke_color=rgba(dark), shadow=4)
    text = drawable_text(name or "", DISPLAY) or "Achievement"
    title = (fit_text(text, DISPLAY, 48, room - 76, min_size=28, **style)
             or ellipsize(text, DISPLAY, 28, room - 76, **style))
    lines = [Text(line, HAND, 28, line_height=1.15, stroke=5, stroke_color=ink) for line in wrap_lines(
        drawable_text(description or "", HAND), HAND, 28, min(520, room),
        2 if progress else 3)]
    laid_out, widths = achievement_stats(stats, room, ink)

    title_height = 12 + 48 + 6
    lines_height = sum(line.height for line in lines)
    stats_height = 4 + 20 + 7 + laid_out[0][1].height + 3
    heights = [22, title_height, stats_height]
    heights += [lines_height] if lines else []
    heights += [62] if progress else []
    top = (ACHIEVEMENT_TOP + ACHIEVEMENT_BOTTOM - sum(heights)
           - ACHIEVEMENT_GAP * (len(heights) - 1)) / 2

    draw_glowing_text(canvas, [(label, left, top)], ink)
    top += 22 + ACHIEVEMENT_GAP
    title_width = title.width + 76
    body = strip(title_width, title_height, rgba(fill), CLIP_BANNER,
                 lambda image, draw: title.draw(draw, 38, 12 + (48 - title.height) / 2))
    place(canvas, with_drop_shadow(body, 5), left, top, title_width, title_height, rotate=-1.5)
    top += title_height + ACHIEVEMENT_GAP
    if lines:
        draw_glowing_text(canvas, [(line, left, top + index * line.height)
                                   for index, line in enumerate(lines)], ink)
        top += lines_height + ACHIEVEMENT_GAP
    if progress:
        draw_achievement_progress(canvas, left, top, *progress, ink)
        top += 62 + ACHIEVEMENT_GAP
    draw_achievement_stats(canvas, left, top + 4, laid_out, widths)
    return clip_to(canvas, rounded_mask(ACHIEVEMENT_WIDTH, ACHIEVEMENT_HEIGHT, 24))


def render_achievement_card(**fields):
    """One achievement as PNG bytes, for the player named top-right.

    A badge: `icon_png`, `unlocked`, `unlocked_date` (text), `category`
    (text after "Achievement ·"), `progress` ((current, goal), shown while
    locked), `rarity` ("4.2%") and `owners`; what's None is left out.
    A map achievement is one with a `map_name`: `thumbnail_png`,
    `difficulty` ("High Hard", None for "Not set") and `completions`. It has
    no locked look. `name` and `description` are shared.
    """
    return png_bytes(compose_achievement_card(**fields))
