"""The orb's chat, drawn: a slim glassy bar to type in, and speech bubbles that come out of the orb (jevh/orb.py shows
them in layered windows, so they are see-through around their shapes, with soft shadows, like the orb).

Pure Pillow (fonts from Windows or macOS when there, Pillow's own otherwise), so it is tested and previewed without a screen.
Each draw returns a straight-alpha RGBA image and the regions that can be clicked in it (name -> box). Two palettes,
dark and light; jevh/orb.py follows Windows' app theme.
"""
from __future__ import annotations

import math
import os
import re
import sys
from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

FONT_DIR = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
PANEL = (19, 25, 35)            # the glass: deep blue-grey ...
PANEL_A = 236                   # ... nearly opaque at the default glass, so text reads on any wallpaper
GLASS = 10                      # how glassy the chat is, 0 (solid) to 100: the Settings tab sets it (appearance.orb_glass)
EDGE = (110, 205, 255)          # a thin water-blue rim, the orb's colour
TEXT, MUTED, LINK = (232, 238, 246), (140, 152, 170), (120, 205, 255)
ACCENT, AMBER = (64, 170, 245), (255, 176, 72)
CODE_BG = (33, 41, 56)
BAR_H, BUBBLE_W, BUBBLE_MAX_H, PAD = 40, 340, 330, 14

THEMES = {
    "dark": {"panel": PANEL, "edge": EDGE, "text": TEXT, "muted": MUTED, "link": LINK, "accent": ACCENT, "amber": AMBER,
             "red": (255, 120, 120), "code": CODE_BG, "pill": (44, 58, 80), "off": (44, 54, 70), "shadow": 120,
             "thumb": (255, 255, 255, 60)},
    "light": {"panel": (247, 249, 252), "edge": (80, 165, 230), "text": (22, 27, 36), "muted": (96, 106, 122),
              "link": (16, 112, 200), "accent": (36, 136, 232), "amber": (184, 104, 0), "red": (196, 44, 44),
              "code": (232, 236, 243), "pill": (228, 238, 250), "off": (214, 221, 231), "shadow": 70,
              "thumb": (0, 0, 0, 50)},
}


def palette(theme: str | None) -> dict:
    return THEMES.get(theme or "dark", THEMES["dark"])


MAC_FONT_DIR = "/System/Library/Fonts"
MAC_EMOJI = 160                 # Apple Color Emoji is pictures, not outlines, in a few sizes: the biggest, scaled to fit


def _mac_font(size: int, kind: str):
    """San Francisco (one file, its weight and optical size set as axes), its mono, and Apple's emoji."""
    if kind == "emoji":
        return ImageFont.truetype(os.path.join(MAC_FONT_DIR, "Apple Color Emoji.ttc"), MAC_EMOJI)
    f = ImageFont.truetype(os.path.join(MAC_FONT_DIR, "SFNSMono.ttf" if kind == "mono" else "SFNS.ttf"), size)
    want = {"Weight": 600 if kind == "bold" else 400, "Optical Size": size}
    axes = []
    for a in f.get_variation_axes():
        name = a["name"].decode() if isinstance(a["name"], bytes) else str(a["name"])
        axes.append(min(a["maximum"], max(a["minimum"], want.get(name, a["default"]))))
    f.set_variation_by_axes(axes)
    return f


@lru_cache(maxsize=48)
def font(size: int, kind: str = "text"):
    if sys.platform == "darwin":
        try:
            return _mac_font(size, kind)
        except (OSError, KeyError, NotImplementedError):   # (a Pillow without variable fonts)
            if kind != "emoji":
                try:
                    return ImageFont.truetype(os.path.join(MAC_FONT_DIR, "Menlo.ttc" if kind == "mono" else "Helvetica.ttc"), size)
                except OSError:
                    pass
    names = {"text": ["segoeui.ttf"], "bold": ["segoeuisb.ttf", "segoeuib.ttf", "segoeui.ttf"],
             "mono": ["consola.ttf", "cour.ttf"], "emoji": ["seguiemj.ttf"]}[kind]
    for n in names:
        try:
            return ImageFont.truetype(os.path.join(FONT_DIR, n), size)
        except OSError:
            continue
    if kind == "emoji":
        return None
    try:
        return ImageFont.load_default(size)
    except TypeError:   # (an old Pillow)
        return ImageFont.load_default()


# ---------------------------------------------------------------------- text with emoji in it
def _is_emoji(ch: str) -> bool:
    cp = ord(ch)
    return cp >= 0x1F000 or 0x2600 <= cp <= 0x27BF or cp in (0xFE0F, 0x200D, 0x2B50, 0x2B55, 0x2B06, 0x2B07, 0x2934, 0x2935)


def _runs(text: str) -> list[tuple[bool, str]]:
    out: list[tuple[bool, str]] = []
    for ch in text:
        e = _is_emoji(ch)
        if out and out[-1][0] == e:
            out[-1] = (e, out[-1][1] + ch)
        else:
            out.append((e, ch))
    return out


def _efont(f):
    size = getattr(f, "size", None)
    return font(size, "emoji") if size else None


def _emoji_scale(f, ef) -> float:
    """How much an emoji font's pictures shrink to sit beside `f` (1: it has that size itself)."""
    return 1.0 if ef.size == f.size else 1.17 * f.size / ef.size


def _draw_emoji(d: ImageDraw.ImageDraw, x: float, y: float, s: str, f, ef) -> None:
    k = _emoji_scale(f, ef)
    if k == 1.0:
        d.text((x, y), s, font=ef, embedded_color=True, anchor="lm")
        return
    w, h = max(1, math.ceil(ef.getlength(s))), round(ef.size * 1.3)
    big = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(big).text((0, h / 2), s, font=ef, embedded_color=True, anchor="lm")
    box = big.getbbox()
    if not box:
        return
    small = big.crop((0, box[1], w, box[3]))
    small = small.resize((max(1, round(small.width * k)), max(1, round(small.height * k))), Image.LANCZOS)
    d._image.alpha_composite(small, (max(0, round(x)), max(0, round(y - small.height / 2))))


MAC_OTHER = "/System/Library/Fonts/Supplemental/Arial Unicode.ttf"   # Chinese, Japanese, Korean...: San Francisco has none


@lru_cache(maxsize=8)
def _other_font(size: int):
    try:
        return ImageFont.truetype(MAC_OTHER, size)
    except OSError:
        return None


@lru_cache(maxsize=2048)
def _lacks(f, ch: str) -> bool:
    """`f` would draw its "no such character" box for `ch`."""
    a, b = f.getmask(ch), f.getmask("\U0010fffe")
    return a.size == b.size and bytes(a) == bytes(b)


def _pieces(text: str, f) -> list[tuple[bool, str, object]]:
    """`text` cut where the font changes: (emoji?, the piece, its font). On a Mac, what `f` has no letters for comes from
    another font."""
    out: list[tuple[bool, str, object]] = []
    for e, s in _runs(text):
        if e or s.isascii() or sys.platform != "darwin" or not getattr(f, "size", None):
            out.append((e, s, _efont(f) if e else f))
            continue
        at = len(out)
        for ch in s:
            g = (_other_font(f.size) if ord(ch) > 0x2FF and _lacks(f, ch) else None) or f
            if len(out) > at and out[-1][2] is g:
                out[-1] = (False, out[-1][1] + ch, g)
            else:
                out.append((False, ch, g))
    return out


def text_len(f, text: str) -> float:
    """How wide `text` is in `f`, emoji drawn from the system's emoji font."""
    if text.isascii():
        return f.getlength(text)
    return sum(g.getlength(s) * _emoji_scale(f, g) if e and g else (g or f).getlength(s) for e, s, g in _pieces(text, f))


def draw_text(d: ImageDraw.ImageDraw, xy, text: str, f, fill) -> None:
    """Text at (x, middle y), with emoji in colour (anchor: left-middle)."""
    x, y = xy
    if text.isascii():
        d.text((x, y), text, font=f, fill=fill, anchor="lm")
        return
    for e, s, g in _pieces(text, f):
        if e and g is not None:
            _draw_emoji(d, x, y, s, f, g)
            x += g.getlength(s) * _emoji_scale(f, g)
        else:
            d.text((x, y), s, font=g or f, fill=fill, anchor="lm")
            x += (g or f).getlength(s)


def _shadow(size, box, radius, blur, alpha=110):
    layer = Image.new("L", size, 0)
    ImageDraw.Draw(layer).rounded_rectangle(box, radius, fill=alpha)
    return layer.filter(ImageFilter.GaussianBlur(blur))


def tint_alpha(glass: float) -> int:
    """How opaque the glass's tint is: 0 -> 250 (solid), the default 10 -> 236, 100 -> 110 (more of what is behind shows;
    jevh/orb.py frosts that, so text still reads)."""
    g = min(100.0, max(0.0, float(glass))) / 100
    return round(250 - 140 * g)


def _compose(size, shape, shadow, fill_rgb, fill_a, edge_a=70, glass=GLASS, edge=EDGE):
    """A shape (an L mask) with its shadow underneath and a thin rim of the orb's blue. The more glass, the stronger the
    sheen across its top and the brighter its rim. The shape is kept in img.info["shape"] (jevh/orb.py frosts under it)."""
    g = min(100.0, max(0.0, float(glass))) / 100
    edge_a = round(edge_a + 90 * g)
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    sh = Image.new("RGBA", size, (0, 0, 0, 0))
    sh.putalpha(shadow)
    img.alpha_composite(sh)
    body = Image.new("RGBA", size, fill_rgb + (0,))
    body.putalpha(shape.point(lambda v: v * fill_a // 255))
    img.alpha_composite(body)
    rim = shape.filter(ImageFilter.MaxFilter(3))
    edge_l = Image.eval(Image.fromarray(np.clip(np.asarray(rim, np.int16) - np.asarray(shape.filter(ImageFilter.MinFilter(3)), np.int16), 0, 255).astype(np.uint8)), lambda v: v * edge_a // 255)
    e = Image.new("RGBA", size, edge + (0,))
    e.putalpha(edge_l)
    img.alpha_composite(e)
    if g > 0.15:   # the sheen: light on the top of the glass, fading out by its middle
        ys, _ = np.nonzero(np.asarray(shape) > 127)
        if len(ys):
            top, bot = ys.min(), ys.max()
            ramp = np.clip(1 - (np.arange(size[1]) - top) / max(1, (bot - top) * 0.55), 0, 1)
            a = (np.asarray(shape, np.float32) / 255) * ramp[:, None] * (34 * g)
            sheen = Image.new("RGBA", size, (255, 255, 255, 0))
            sheen.putalpha(Image.fromarray(a.astype(np.uint8)))
            img.alpha_composite(sheen)
    img.info["shape"] = shape
    return img


def _dots(d, cx, cy, s, tick, color, gap=7.0, r=2.4):
    """Three dots that pulse one after another (what shows while it works)."""
    for i in range(3):
        phase = (tick - i * 2) % 9
        lift = max(0.0, 1 - abs(phase - 2) / 2.5)          # 0..1, a short pulse per dot
        rr = (r + 0.9 * lift) * s
        y = cy - 2.2 * lift * s
        x = cx + (i - 1) * gap * s
        c = tuple(int(v) for v in color[:3]) + (int(130 + 125 * lift),)
        d.ellipse((x - rr, y - rr, x + rr, y + rr), fill=c)


# ---------------------------------------------------------------------- the bar
def draw_bar(text: str, width: int, scale: float = 1.0, caret: bool = True, caret_at: int | None = None,
             secret: bool = False, placeholder: str = "Ask anything...", busy: bool = False, glass: float = GLASS,
             theme: str = "dark", hint: str = "", tick: int = 0, selected: bool = False):
    """The input bar, `width` px wide (it slides out: any width from its height up). hint: a faint keycap on the right
    while it is empty (the hotkey). selected: the whole text is selected (ctrl+a). -> (image, regions)"""
    p = palette(theme)
    s = scale
    h, m = round(BAR_H * s), round(10 * s)                 # m: room for the shadow
    W, H = max(width, h) + 2 * m, h + 2 * m
    box = (m, m, m + max(width, h) - 1, m + h - 1)
    shape = Image.new("L", (W, H), 0)
    ImageDraw.Draw(shape).rounded_rectangle(box, h // 2, fill=255)
    img = _compose((W, H), shape, _shadow((W, H), (m + 2, m + 4, box[2] - 2, box[3] + 3), h // 2, 6 * s, p["shadow"] - 10),
                   p["panel"], tint_alpha(glass), glass=glass, edge=p["edge"])
    d = ImageDraw.Draw(img)
    regions = {}
    f = font(round(14 * s))
    send_r = round(14 * s)
    sx, sy = box[2] - round(6 * s) - send_r, (box[1] + box[3]) // 2
    room = box[2] - box[0] - h // 2 - 2 * send_r - round(18 * s)
    if room > 20:   # (still sliding out: no text yet)
        shown = ("\u2022" * len(text)) if secret else text
        x0, y = box[0] + h // 2, (box[1] + box[3]) // 2
        if shown:
            caret_at = len(shown) if caret_at is None else caret_at
            # keep the caret in view: drop characters from the left until the part before it fits
            start = 0
            while start < caret_at and text_len(f, shown[start:caret_at]) > room - 4:
                start += 1
            vis = shown[start:]
            while vis and text_len(f, vis) > room:
                vis = vis[:-1]
            if selected:
                d.rounded_rectangle((x0 - 2 * s, y - 10 * s, x0 + text_len(f, vis) + 2 * s, y + 10 * s), round(3 * s),
                                    fill=p["accent"] + (90,))
            draw_text(d, (x0, y), vis, f, p["text"])
            cx = x0 + text_len(f, shown[start:caret_at])
        else:
            d.text((x0, y), placeholder, font=f, fill=p["muted"], anchor="lm")
            cx = x0
            if hint:
                fh = font(round(11.5 * s))
                hw = fh.getlength(hint)
                if x0 + f.getlength(placeholder) + hw + 24 * s < sx - send_r - 8 * s:
                    hx = sx - send_r - round(10 * s) - hw
                    d.rounded_rectangle((hx - 6 * s, y - 9 * s, hx + hw + 6 * s, y + 9 * s), round(5 * s),
                                        outline=p["muted"] + (90,), width=max(1, round(s)))
                    d.text((hx, y), hint, font=fh, fill=p["muted"], anchor="lm")
        if caret:
            d.line((cx + 1, y - 9 * s, cx + 1, y + 9 * s), fill=p["link"], width=max(1, round(1.4 * s)))
        # the send button: a filled circle with an arrow once there is something to send; pulsing dots while it works
        if busy and not text:
            _dots(d, sx - 4 * s, sy, s, tick, p["link"], gap=6.5, r=2.0)
        else:
            on = bool(text)
            d.ellipse((sx - send_r, sy - send_r, sx + send_r, sy + send_r), fill=p["accent"] if on else p["off"])
            a = 6 * s
            col = (255, 255, 255) if on else p["muted"]
            d.line((sx, sy + a, sx, sy - a), fill=col, width=max(1, round(2 * s)))
            d.line((sx - a * 0.8, sy - a * 0.2, sx, sy - a, sx + a * 0.8, sy - a * 0.2), fill=col, width=max(1, round(2 * s)),
                   joint="curve")
        regions["send"] = (sx - send_r, sy - send_r, sx + send_r, sy + send_r)
    regions["bar"] = box
    return img, regions


# ---------------------------------------------------------------------- the speech bubble
def _inline(line: str) -> str:
    """Markdown inline marks, dropped (the words stay): bold, italics, code, links ([text](url) -> text)."""
    line = re.sub(r"!?\[([^\]]+)\]\((?:[^()\s]+)\)", r"\1", line)
    line = re.sub(r"<(https?://[^>\s]+)>", r"\1", line)
    line = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: m.group(1) or m.group(2), line)
    line = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?!\w)", r"\1", line)
    line = re.sub(r"(?<![\w_])_(?!\s)(.+?)(?<!\s)_(?![\w_])", r"\1", line)
    line = re.sub(r"`([^`]+)`", r"\1", line)
    return line


def _plain(text: str) -> list[tuple[str, str]]:
    """Markdown, roughly: -> [(kind, line)], kind = text | head | bullet | sub (a nested bullet) | num ("3.\\tline") |
    quote | code | rule | gap. Inline marks are dropped (the words stay); code blocks are kept as code lines."""
    out, code = [], False
    for raw in str(text or "").replace("\r", "").replace("\t", "    ").split("\n"):
        if raw.strip().startswith("```"):
            code = not code
            continue
        if code:
            out.append(("code", raw.rstrip()))
            continue
        if not raw.strip():
            if out and out[-1][0] != "gap":
                out.append(("gap", ""))
            continue
        if re.match(r"^\s*([-*_])(\s*\1){2,}\s*$", raw):
            out.append(("rule", ""))
            continue
        m = re.match(r"^\s*#{1,6}\s+(.*)$", raw)
        if m:
            out.append(("head", _inline(m.group(1)).strip()))
            continue
        m = re.match(r"^(\s*)[-*+\u2022]\s+(.*)$", raw)
        if m:
            out.append(("sub" if len(m.group(1)) >= 2 else "bullet", _inline(m.group(2)).strip()))
            continue
        m = re.match(r"^\s*(\d{1,3}|[a-z])[.)]\s+(.*)$", raw)
        if m:
            out.append(("num", f"{m.group(1)}.\t{_inline(m.group(2)).strip()}"))
            continue
        m = re.match(r"^\s*>\s?(.*)$", raw)
        if m:
            out.append(("quote", _inline(m.group(1)).strip()))
            continue
        out.append(("text", _inline(raw).strip()))
    while out and out[0][0] == "gap":
        out.pop(0)
    while out and out[-1][0] == "gap":
        out.pop()
    return out


def _wrap(text: str, f, width: float) -> list[str]:
    words, lines, cur = text.split(" "), [], ""
    for w in words:
        nxt = f"{cur} {w}" if cur else w
        if text_len(f, nxt) <= width:
            cur = nxt
            continue
        if cur:
            lines.append(cur)
        while text_len(f, w) > width:   # a word longer than the line (a URL): cut it after a / or - where it can
            k = len(w)
            while k > 1 and text_len(f, w[:k]) > width:
                k -= 1
            cut = max(w.rfind("/", 0, k), w.rfind("-", 0, k), w.rfind("?", 0, k), w.rfind("&", 0, k))
            k = cut + 1 if cut > k // 2 else k
            lines.append(w[:k])
            w = w[k:]
        cur = w
    lines.append(cur)
    return lines


def _clip(lines: list[str], n: int, f, width: float) -> list[str]:
    """At most n lines; the last ends with an ellipsis when some were left out."""
    if len(lines) <= n:
        return lines
    last = lines[n - 1]
    while last and text_len(f, last + "\u2026") > width:
        last = last[:-1]
    return lines[:n - 1] + [last.rstrip() + "\u2026"]


LABELS = {"question": "Asking you", "error": "Something went wrong"}


def layout(model: dict, scale: float = 1.0) -> list[tuple]:
    """The bubble's content as drawable rows: (kind, text, font, height)."""
    s = scale
    f, fb, fm, fs = font(round(14 * s)), font(round(14 * s), "bold"), font(round(12.5 * s), "mono"), font(round(12 * s))
    inner = round((BUBBLE_W - 2 * PAD) * s) - round(16 * s)   # (room for the close cross / the scroll thumb)
    rows = []
    kind = model.get("kind")
    label = model.get("label") or LABELS.get(kind)
    if label:
        rows.append(("label", label, font(round(11 * s), "bold"), round(18 * s)))
    if model.get("you"):
        for line in _clip(_wrap(" ".join(str(model["you"]).split()), fs, inner), 2, fs, inner):
            rows.append(("you", line, fs, round(18 * s)))
        rows.append(("gap", "", f, round(6 * s)))
    if kind == "waiting":
        rows.append(("status", model.get("status") or "Working", f, round(24 * s)))
        return rows
    for k, line in _plain(model.get("text", "")):
        if k == "gap":
            rows.append(("gap", "", f, round(8 * s)))
        elif k == "rule":
            rows.append(("rule", "", f, round(12 * s)))
        elif k == "code":
            for part in _wrap(line or " ", fm, inner - 12 * s) or [""]:
                rows.append(("code", part, fm, round(18 * s)))
        elif k in ("bullet", "sub"):
            ind = 14 if k == "bullet" else 28
            for i, part in enumerate(_wrap(line, f, inner - ind * s)):
                rows.append((k if i == 0 else f"indent{ind}", part, f, round(20 * s)))
        elif k == "num":
            n, rest = line.split("\t", 1)
            for i, part in enumerate(_wrap(rest, f, inner - 20 * s)):
                rows.append(("num" if i == 0 else "indent20", f"{n}\t{part}" if i == 0 else part, f, round(20 * s)))
        elif k == "quote":
            for part in _wrap(line, f, inner - 12 * s):
                rows.append(("quote", part, f, round(20 * s)))
        else:
            fk = fb if kind == "question" or k == "head" else f
            for part in _wrap(line, fk, inner):
                rows.append(("text", part, fk, round(20 * s)))
    return rows


def draw_bubble(model: dict, scale: float = 1.0, tail: str = "right", below: bool = False, scroll: int = 0,
                tick: int = 0, glass: float = GLASS, theme: str = "dark", elapsed: float | None = None):
    """A speech bubble, its tail pointing at the orb (tail: the side the orb is on; below: the bubble is under the orb).
    model: {kind: reply | waiting | question | error | note, text, you (what was asked), label, status (waiting),
    who (waiting: who works on it), options: [...], persona, seconds, copied}. elapsed: seconds it has been waiting.
    -> (image, regions, overflow): regions: close, open, copy, option:<i>; overflow: how far it scrolls."""
    p = palette(theme)
    s = scale
    kind = model.get("kind")
    rows = layout(model, s)
    options = list(model.get("options") or [])[:6] if kind == "question" else []
    fo, fs = font(round(13 * s)), font(round(12 * s))
    content_h = sum(r[3] for r in rows)
    opt_h = 0
    opt_rows: list[list[tuple[str, int]]] = []
    inner = round((BUBBLE_W - 2 * PAD) * s)
    if options:   # option pills, flowing onto as many lines as they need
        line, used = [], 0
        for i, o in enumerate(options):
            w = min(inner, round(text_len(fo, o) + 24 * s))
            if line and used + w > inner:
                opt_rows.append(line)
                line, used = [], 0
            line.append((o, i))
            used += w + round(6 * s)
        opt_rows.append(line)
        opt_h = len(opt_rows) * round(34 * s) + round(4 * s)
    foot_h = 0 if kind == "waiting" else round(26 * s)
    view_h = min(content_h, round(BUBBLE_MAX_H * s) - opt_h - foot_h)
    overflow = max(0, content_h - view_h)
    scroll = max(0, min(scroll, overflow))
    bw = round(BUBBLE_W * s)
    if content_h < view_h + 1 and not options:   # a short reply: as wide as it needs
        def row_w(r):
            extra = {"bullet": 14, "sub": 28, "num": 20, "quote": 12, "status": 70}.get(r[0], 0)
            extra = int(r[0][6:]) if r[0].startswith("indent") else extra
            return text_len(r[2], r[1].split("\t")[-1]) + extra * s
        least = 200 if kind == "waiting" else (230 if foot_h else 120)
        widest = max([row_w(r) for r in rows] + [least * s])
        bw = min(bw, round(widest + 2 * PAD * s + 30 * s))
    bh = round(PAD * s) + view_h + opt_h + foot_h + round((10 if kind == "waiting" else 4) * s)
    m, tl = round(14 * s), round(12 * s)                      # margin for the shadow, tail length
    W, H = bw + 2 * m, bh + 2 * m + tl
    top = m + (tl if below else 0)
    box = (m, top, m + bw - 1, top + bh - 1)
    shape = Image.new("L", (W, H), 0)
    ds = ImageDraw.Draw(shape)
    r = round(16 * s)
    ds.rounded_rectangle(box, r, fill=255)
    tx = box[2] - round(30 * s) if tail == "right" else box[0] + round(30 * s)
    if below:
        ds.polygon([(tx - 9 * s, box[1] + 1), (tx + 9 * s, box[1] + 1), (tx + (8 if tail == "right" else -8) * s, box[1] - tl)], fill=255)
    else:
        ds.polygon([(tx - 9 * s, box[3] - 1), (tx + 9 * s, box[3] - 1), (tx + (8 if tail == "right" else -8) * s, box[3] + tl)], fill=255)
    shadow = shape.filter(ImageFilter.GaussianBlur(7 * s)).point(lambda v: v * p["shadow"] // 255)
    shadow = Image.fromarray(np.roll(np.asarray(shadow), round(4 * s), axis=0))
    img = _compose((W, H), shape, shadow, p["panel"], tint_alpha(glass), glass=glass, edge=p["edge"])
    d = ImageDraw.Draw(img)
    regions = {}
    # the content, scrolled, clipped to the view
    layer = Image.new("RGBA", (bw, max(1, content_h)), (0, 0, 0, 0))
    dl = ImageDraw.Draw(layer)
    y = 0
    x0 = round(PAD * s)
    label_col = {"error": p["red"], "question": p["amber"]}.get(kind, p["link"])
    for rk, text, f, rh in rows:
        mid = y + rh // 2
        if rk == "status":
            _dots(dl, x0 + 8 * s, mid, s, tick, p["link"])
            who = model.get("who")
            line = text + (f"  \u00b7  {who}" if who and text == "Working" else "")
            draw_text(dl, (x0 + 24 * s, mid), line, f, p["text"])
            if elapsed is not None and elapsed >= 3:
                t = f"{int(elapsed)}s" if elapsed < 60 else f"{int(elapsed // 60)}m {int(elapsed % 60):02d}s"
                dl.text((bw - x0, mid), t, font=fs, fill=p["muted"], anchor="rm")
        elif rk == "label":
            dl.text((x0, mid), text.upper(), font=f, fill=label_col, anchor="lm")
        elif rk == "you":
            draw_text(dl, (x0, mid), text, f, p["muted"])
        elif rk == "code":
            dl.rectangle((x0 - 4 * s, y, bw - x0 + 4 * s, y + rh), fill=p["code"] + (255,))
            dl.text((x0 + 2 * s, mid), text, font=f, fill=p["text"], anchor="lm")
        elif rk == "rule":
            dl.line((x0, mid, bw - x0, mid), fill=p["muted"] + (90,), width=max(1, round(s)))
        elif rk in ("bullet", "sub"):
            bx = x0 + (2 if rk == "bullet" else 16) * s
            if rk == "bullet":
                dl.ellipse((bx, mid - 2.2 * s, bx + 4.4 * s, mid + 2.2 * s), fill=p["link"])
            else:
                dl.ellipse((bx, mid - 2 * s, bx + 4 * s, mid + 2 * s), outline=p["link"], width=max(1, round(s)))
            draw_text(dl, (x0 + (14 if rk == "bullet" else 28) * s, mid), text, f, p["text"])
        elif rk == "num":
            n, rest = text.split("\t", 1)
            dl.text((x0 + 14 * s, mid), n, font=f, fill=p["link"], anchor="rm")
            draw_text(dl, (x0 + 20 * s, mid), rest, f, p["text"])
        elif rk.startswith("indent"):
            draw_text(dl, (x0 + int(rk[6:]) * s, mid), text, f, p["text"])
        elif rk == "quote":
            dl.line((x0 + 2 * s, y + 2 * s, x0 + 2 * s, y + rh - 2 * s), fill=p["edge"] + (160,), width=max(2, round(2.5 * s)))
            draw_text(dl, (x0 + 12 * s, mid), text, f, p["muted"])
        elif rk == "text":
            draw_text(dl, (x0, mid), text, f, p["text"])
        y += rh
    view = layer.crop((0, scroll, bw, scroll + view_h)) if content_h else layer
    if overflow:   # fade the cut edges, and a slim thumb that says how much more there is
        a = np.asarray(view.getchannel("A"), np.float32)
        n = min(round(18 * s), a.shape[0] // 3)
        if scroll < overflow:
            a[-n:] *= np.linspace(1, 0, n)[:, None]
        if scroll > 0:
            a[:n] *= np.linspace(0, 1, n)[:, None]
        view.putalpha(Image.fromarray(a.astype(np.uint8)))
    img.alpha_composite(view, (box[0], box[1] + round(PAD * s)))
    if overflow:
        track_top, track_h = box[1] + round(30 * s), view_h - round(20 * s)
        th = max(round(24 * s), round(track_h * view_h / content_h))
        ty = track_top + round((track_h - th) * scroll / overflow)
        tx0 = box[2] - round(7 * s)
        d.rounded_rectangle((tx0 - 1.5 * s, ty, tx0 + 1.5 * s, ty + th), round(2 * s), fill=p["thumb"])
    # the option pills
    y = box[1] + round(PAD * s) + view_h + round(4 * s)
    for line in opt_rows:
        x = box[0] + round(PAD * s)
        for o, i in line:
            w = min(inner, round(text_len(fo, o) + 24 * s))
            pill = (x, y, x + w, y + round(28 * s))
            d.rounded_rectangle(pill, round(14 * s), fill=p["pill"] + (255,), outline=p["edge"] + (150,), width=max(1, round(s)))
            o_vis = o
            while o_vis and text_len(fo, o_vis) > w - 18 * s:
                o_vis = (o_vis[:-2] + "\u2026") if len(o_vis) > 2 else ""
            draw_text(d, ((pill[0] + pill[2]) / 2 - text_len(fo, o_vis) / 2, (pill[1] + pill[3]) / 2), o_vis, fo, p["text"])
            regions[f"option:{i}"] = pill
            x += w + round(6 * s)
        y += round(34 * s)
    # the footer: who answered and how long it took, copy, open the full app; the close cross in the corner
    fy = box[3] - foot_h // 2 - round(2 * s)
    if foot_h:
        bits = []
        if model.get("persona") and kind == "reply":
            bits.append(model["persona"].replace("_", " "))
        sec = model.get("seconds")
        if isinstance(sec, (int, float)) and sec >= 1 and kind == "reply":
            bits.append(f"{round(sec)} s" if sec < 90 else f"{int(sec // 60)} min")
        open_txt = "Open in app \u2197"
        ow = fs.getlength(open_txt)
        ox = box[2] - round(PAD * s) - ow
        d.text((ox, fy), open_txt, font=fs, fill=p["link"], anchor="lm")
        regions["open"] = (ox - 4 * s, fy - 10 * s, box[2] - round(PAD * s) + 4 * s, fy + 10 * s)
        right = ox
        if kind in ("reply", "error", "note") and (model.get("text") or "").strip():
            copy_txt = "Copied \u2713" if model.get("copied") else "Copy"
            cw = fs.getlength(copy_txt)
            cxp = ox - round(16 * s) - cw
            d.text((cxp, fy), copy_txt, font=fs, fill=p["muted"] if model.get("copied") else p["link"], anchor="lm")
            regions["copy"] = (cxp - 4 * s, fy - 10 * s, cxp + cw + 4 * s, fy + 10 * s)
            right = cxp
        who = "  \u00b7  ".join(bits)
        if who:
            fx = box[0] + round(PAD * s)
            while who and fx + fs.getlength(who) > right - 10 * s:
                who = (who[:-2] + "\u2026") if len(who) > 2 else ""
            d.text((fx, fy), who, font=fs, fill=p["muted"], anchor="lm")
    if kind != "waiting":
        cx, cy, cr = box[2] - round(14 * s), box[1] + round(13 * s), round(4 * s)
        d.line((cx - cr, cy - cr, cx + cr, cy + cr), fill=p["muted"], width=max(1, round(1.4 * s)))
        d.line((cx - cr, cy + cr, cx + cr, cy - cr), fill=p["muted"], width=max(1, round(1.4 * s)))
        regions["close"] = (cx - 10 * s, cy - 10 * s, cx + 10 * s, cy + 10 * s)
    regions["bubble"] = box
    regions["tail_x"] = tx
    return img, regions, overflow


def frost_backdrop(behind: Image.Image, glass: float = GLASS, scale: float = 1.0) -> Image.Image:
    """What is on the screen behind the chat, frosted: blurred (more, the more glass) and a little more colourful."""
    g = min(100.0, max(0.0, float(glass))) / 100
    blurred = behind.convert("RGB").filter(ImageFilter.GaussianBlur((5 + 15 * g) * scale))
    return ImageEnhance.Color(blurred).enhance(1 + 0.4 * g)


def frost(img: Image.Image, backdrop: Image.Image | None) -> Image.Image:
    """Frosted glass: `backdrop` (frost_backdrop of the screen behind the picture, the same size) under the glass's shape,
    the tint and the text over it. The shadow outside the shape is left as it is. Nothing behind: the picture as it is."""
    shape = img.info.get("shape")
    if backdrop is None or shape is None or backdrop.size != img.size:
        return img
    base = backdrop.convert("RGBA")
    base.putalpha(shape)
    base.alpha_composite(img)   # (outside the shape `base` is clear: the shadow comes through as it was)
    base.info["shape"] = shape
    return base


def premultiplied(img: Image.Image) -> bytes:
    """Straight RGBA -> the premultiplied BGRA bytes UpdateLayeredWindow wants."""
    a = np.asarray(img, np.float32)
    al = a[..., 3:4] / 255
    out = np.dstack([a[..., 2:3] * al, a[..., 1:2] * al, a[..., 0:1] * al, a[..., 3:4]])
    return np.clip(out + 0.5, 0, 255).astype(np.uint8).tobytes()
