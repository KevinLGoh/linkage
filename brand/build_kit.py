"""Draws the final logo (concept K) as outlines and exports the kit to brand/kit."""
import json
import re
from math import atan2, ceil, cos, hypot, pi, radians, sin, sqrt
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw

KIT = Path(__file__).parent / "kit"
INK, PAPER, BLUE = "#16141C", "#F4F2F6", "#5B8CFF"


def f(*v):
    return " ".join(f"{x:.2f}".rstrip("0").rstrip(".") for x in v)


def poly(*pts):
    return "M" + "L".join(f(*p) for p in pts) + "Z"


def rect(x, y, w, h):
    return poly((x, y), (x + w, y), (x + w, y + h), (x, y + h))


def disc(cx, cy, r):
    return f"M{f(cx - r, cy)}A{f(r, r)} 0 1 1 {f(cx + r, cy)}A{f(r, r)} 0 1 1 {f(cx - r, cy)}Z"


def band(cx, cy, ro, ri, a, b):
    """An annular band from angle a clockwise to angle b, in degrees."""
    p = lambda r, t: (cx + r * cos(radians(t)), cy + r * sin(radians(t)))
    big = int(b - a > 180)
    return (f"M{f(*p(ro, a))}A{f(ro, ro)} 0 {big} 1 {f(*p(ro, b))}L{f(*p(ri, b))}"
            f"A{f(ri, ri)} 0 {big} 0 {f(*p(ri, a))}Z")


def bar(p, q, t):
    d = hypot(q[0] - p[0], q[1] - p[1])
    nx, ny = -(q[1] - p[1]) / d * t / 2, (q[0] - p[0]) / d * t / 2
    return poly((p[0] + nx, p[1] + ny), (q[0] + nx, q[1] + ny), (q[0] - nx, q[1] - ny), (p[0] - nx, p[1] - ny))


def thread(p, c, q, t):
    """The outline of a quadratic curve stroked at thickness t."""
    def side(s):
        def offset(a, b):
            d = hypot(b[0] - a[0], b[1] - a[1])
            n = (-(b[1] - a[1]) / d * s, (b[0] - a[0]) / d * s)
            return (a[0] + n[0], a[1] + n[1]), (b[0] + n[0], b[1] + n[1])
        (a, b), (d, e) = offset(p, c), offset(c, q)
        den = (a[0] - b[0]) * (d[1] - e[1]) - (a[1] - b[1]) * (d[0] - e[0])
        m, n = a[0] * b[1] - a[1] * b[0], d[0] * e[1] - d[1] * e[0]
        return a, ((m * (d[0] - e[0]) - (a[0] - b[0]) * n) / den, (m * (d[1] - e[1]) - (a[1] - b[1]) * n) / den), e
    a = side(t / 2)
    z = side(-t / 2)
    return f"M{f(*a[0])}Q{f(*a[1])} {f(*a[2])}L{f(*z[2])}Q{f(*z[1])} {f(*z[0])}Z"


def web(reach, rings, t, sag, margin=10):
    """A web centred on the 256 canvas; each ring is drawn at one share of every spoke."""
    n = len(reach)
    ang = [radians(-90 + 360 / n * k) for k in range(n)]
    ends = [(r * cos(a), r * sin(a)) for r, a in zip(reach, ang)]
    def size(v):
        # A spoke's square end reaches t/2 sideways from its tip.
        return [(e[v] + s * t / 2 * (-sin(a) if v == 0 else cos(a))) for e, a in zip(ends, ang) for s in (-1, 1)]
    x0, x1, y0, y1 = min(size(0)), max(size(0)), min(size(1)), max(size(1))
    k = (256 - 2 * margin) / max(x1 - x0, y1 - y0)
    ox, oy = 128 - k * (x0 + x1) / 2, 128 - k * (y0 + y1) / 2
    at = lambda r, a: (ox + k * r * cos(a), oy + k * r * sin(a))
    out = [bar((ox, oy), at(r, a), t * k) for r, a in zip(reach, ang)]
    for share in rings:
        for i in range(n):
            j = (i + 1) % n
            mid = ang[i] + pi / n
            out.append(thread(at(share * reach[i], ang[i]), at(sag * share * (reach[i] + reach[j]) / 2, mid),
                              at(share * reach[j], ang[j]), t * k))
    return out


REACH = [122, 88, 120, 78, 112, 92, 116]
MARK = web(REACH, (.52, .88), 11, .76)
MARK_REVERSED = web(REACH, (.52, .88), 10.2, .76)
# The small cut keeps the uneven outline with fewer, heavier parts.
MARK_SMALL = web([122, 98, 120, 90, 114], (.86,), 15, .6, 6)

KERN = {"li": 8, "in": 8, "nk": 8, "ka": -14, "ag": 2, "ge": -2}


def wordmark(x=0, t=24):
    out, text = [], "linkage"
    for i, ch in enumerate(text):
        c, R, adv = x + 60, 61, 120
        if ch == "l":
            out.append(rect(x, -178, t, 178)); adv = t
        elif ch == "i":
            out += [rect(x, -120, t, 120), disc(x + t / 2, -158, 14.5)]; adv = t
        elif ch == "n":
            out += [rect(x, -120, t, 120),
                    f"M{f(x, -70)}A51 51 0 0 1 {f(x + 102, -70)}V0H{f(x + 102 - t)}V-70A27 27 0 0 0 {f(x + t, -70)}Z"]; adv = 101
        elif ch == "k":
            out += [rect(x, -178, t, 178),
                    poly((x + 70, -120), (x + 101, -120), (x + 24, -38.3), (x + 12, -38.3), (x + 12, -58.3)),
                    poly((x + 30.5, -78), (x + 56.8, -78), (x + 104, 0), (x + 77.7, 0))]; adv = 100
        elif ch == "a":
            out += [disc(c, -60, R) + disc(c, -60, R - t), rect(x + 121 - t, -120, t, 120)]
        elif ch == "g":
            out += [disc(c, -60, R) + disc(c, -60, R - t), rect(x + 121 - t, -120, t, 117), band(c, -6, 61, 37, 0, 140)]
        elif ch == "e":
            out += [band(c, -60, R, R - t, 47, 360), rect(x + 14, -72, 90, 24), rect(x + 60, -62, 60.96, 14)]
        x += adv + 20 + KERN.get(text[i:i + 2], 0)
    return out, x - 20


# --- geometry helpers -------------------------------------------------------
TOK = re.compile(r"([MLHVAQZ])|(-?\d*\.?\d+)")


def flatten(d, steps=48):
    """Closed polygons for a path that uses absolute M, L, H, V, A, Q and Z."""
    toks, i, cmd, polys, cur = [m.group(0) for m in TOK.finditer(d)], 0, "", [], (0, 0)
    while i < len(toks):
        if toks[i].isalpha():
            cmd, i = toks[i], i + 1
            if cmd == "Z":
                continue
        n = {"M": 2, "L": 2, "H": 1, "V": 1, "A": 7, "Q": 4}[cmd]
        v, i = [float(t) for t in toks[i:i + n]], i + n
        if cmd == "M":
            polys.append([]); pts = [(v[0], v[1])]; cmd = "L"
        elif cmd == "L":
            pts = [(v[0], v[1])]
        elif cmd == "H":
            pts = [(v[0], cur[1])]
        elif cmd == "V":
            pts = [(cur[0], v[0])]
        elif cmd == "Q":
            pts = [tuple((1 - s) ** 2 * cur[a] + 2 * s * (1 - s) * v[a] + s * s * v[2 + a] for a in (0, 1))
                   for s in (k / steps for k in range(1, steps + 1))]
        else:
            r, big, sweep, e = v[0], v[3], v[4], (v[5], v[6])
            dx, dy = (e[0] - cur[0]) / 2, (e[1] - cur[1]) / 2
            h = sqrt(max(0, r * r - dx * dx - dy * dy)) / hypot(dx, dy) * (1 if big == sweep else -1)
            cx, cy = cur[0] + dx + h * dy, cur[1] + dy - h * dx
            a, b = atan2(cur[1] - cy, cur[0] - cx), atan2(e[1] - cy, e[0] - cx)
            if sweep and b <= a:
                b += 2 * pi
            if not sweep and b >= a:
                b -= 2 * pi
            pts = [(cx + r * cos(a + (b - a) * k / steps), cy + r * sin(a + (b - a) * k / steps)) for k in range(1, steps + 1)]
        polys[-1] += pts
        cur = pts[-1]
    return polys


def placed(paths, dx=0, dy=0, k=1):
    """Moves and scales paths so that exported files carry no transforms."""
    out = []
    for d in paths:
        s, cmd, buf = "", "", []
        for tok in [m.group(0) for m in TOK.finditer(d)] + ["Z"]:
            if tok.isalpha():
                if buf:
                    n = {"M": 2, "L": 2, "H": 1, "V": 1, "A": 7, "Q": 4}[cmd]
                    for j in range(0, len(buf), n):
                        v = buf[j:j + n]
                        if cmd == "H": w = [v[0] * k + dx]
                        elif cmd == "V": w = [v[0] * k + dy]
                        elif cmd == "A": w = [v[0] * k, v[1] * k, v[2], v[3], v[4], v[5] * k + dx, v[6] * k + dy]
                        else: w = [c * k + (dx if a % 2 == 0 else dy) for a, c in enumerate(v)]
                        s += cmd + f(*w)
                buf, cmd = [], tok
                if tok == "Z" and not s.endswith("Z"):
                    s += "Z"
            else:
                buf.append(float(tok))
        out.append(s)
    return out


def bounds(paths):
    pts = [p for d in paths for pl in flatten(d) for p in pl]
    return min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)


# --- compositions: lists of (paths, role) on a canvas -----------------------
def horizontal(mark):
    letters, _ = wordmark()
    x0, y0, x1, y1 = bounds(letters)
    # The x-height sits on the symbol's middle, so the two share one axis.
    parts = [(placed(mark, 0, 0), "mark"), (placed(letters, 280 - x0, 128 + 70), "word")]
    return parts, 280 + x1 - x0 + 10, 256


def stacked(mark):
    letters, _ = wordmark()
    x0, y0, x1, y1 = bounds(letters)
    w = x1 - x0 + 20
    k = 360 / 256
    return [(placed(mark, (w - 360) / 2, 0, k), "mark"), (placed(letters, 10 - x0, 400 - y0), "word")], w, 400 + y1 - y0 + 10


def word_only():
    letters, _ = wordmark()
    x0, y0, x1, y1 = bounds(letters)
    return [(placed(letters, 10 - x0, 10 - y0), "word")], x1 - x0 + 20, y1 - y0 + 20


def symbol(mark):
    return [(mark, "mark")], 256, 256


def svg(comp, colours, tile=None, radius=0):
    parts, w, h = comp
    body = "".join(f'<path fill="{colours[role]}" fill-rule="evenodd" d="{d}"/>' for paths, role in parts for d in paths)
    back = f'<rect width="{f(w)}" height="{f(h)}" rx="{f(radius)}" fill="{tile}"/>' if tile else ""
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {f(w, h)}" role="img"><title>Linkage</title>{back}{body}</svg>\n'


def raster(comp, width, colours, tile=None, radius=0, over=None):
    parts, w, h = comp
    over = over or max(4, min(16, ceil(2048 / width)))
    k = width * over / w
    size = (width * over, round(width * h / w) * over)
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    if tile:
        ImageDraw.Draw(img).rounded_rectangle([0, 0, size[0] - 1, size[1] - 1], radius * k, fill=tile)
    for paths, role in parts:
        mask = Image.new("1", size, 0)
        for d in paths:
            one = Image.new("1", size, 0)
            for pl in flatten(d):
                hole = Image.new("1", size, 0)
                ImageDraw.Draw(hole).polygon([(x * k, y * k) for x, y in pl], fill=1)
                one = ImageChops.logical_xor(one, hole)
            mask = ImageChops.logical_or(mask, one)
        img.paste(Image.new("RGBA", size, colours[role]), (0, 0), mask.convert("L"))
    return img.convert("RGBa").resize((width, size[1] // over), Image.BOX).convert("RGBA")


def icon(mark, share):
    """The mark at one share of a 256 tile, centred."""
    k, m = share, 128 * (1 - share)
    return [(placed(mark, m, m, k), "mark")], 256, 256


def main():
    for d in ("svg", "png", "icons"):
        (KIT / d).mkdir(parents=True, exist_ok=True)
    one = lambda c: {"mark": c, "word": c}
    schemes = {"colour": ({"mark": BLUE, "word": INK}, MARK), "reversed": ({"mark": BLUE, "word": PAPER}, MARK_REVERSED),
               "black": (one("#000000"), MARK), "white": (one("#FFFFFF"), MARK_REVERSED)}
    for name, (col, mark) in schemes.items():
        for layout, comp, px in (("horizontal", horizontal(mark), 1200), ("stacked", stacked(mark), 800),
                                 ("symbol", symbol(mark), 512), ("wordmark", word_only(), 800)):
            (KIT / "svg" / f"linkage-{layout}-{name}.svg").write_text(svg(comp, col))
            raster(comp, px, col).save(KIT / "png" / f"linkage-{layout}-{name}-{px}.png")
        (KIT / "svg" / f"linkage-symbol-small-{name}.svg").write_text(svg(symbol(MARK_SMALL), col))

    tile = one(BLUE)
    fav, app, mask = icon(MARK_SMALL, .94), icon(MARK_REVERSED, .76), icon(MARK_REVERSED, .62)
    (KIT / "icons/favicon.svg").write_text(svg(fav, tile, INK, 48))
    (KIT / "icons/app-icon.svg").write_text(svg(app, tile, INK, 56))
    small = {s: raster(fav, s, tile, INK, 48, 32) for s in (16, 32, 48)}
    small[48].save(KIT / "icons/favicon.ico", sizes=[(s, s) for s in small], append_images=[small[16], small[32]])
    for s, im in small.items():
        im.save(KIT / f"icons/favicon-{s}.png")
    raster(app, 180, tile, INK, 0).save(KIT / "icons/apple-touch-icon.png")
    for s in (192, 512):
        raster(app, s, tile, INK, 56).save(KIT / f"icons/icon-{s}.png")
    raster(mask, 512, tile, INK, 0).save(KIT / "icons/icon-maskable-512.png")
    (KIT / "icons/site.webmanifest").write_text(json.dumps({
        "name": "Linkage", "short_name": "Linkage", "theme_color": INK, "background_color": INK, "display": "standalone",
        "icons": [{"src": f"icon-{s}.png", "sizes": f"{s}x{s}", "type": "image/png"} for s in (192, 512)]
        + [{"src": "icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"}]}, indent=2) + "\n")
    (KIT / "icons/head-snippet.html").write_text(
        '<link rel="icon" href="favicon.ico" sizes="32x32">\n<link rel="icon" href="favicon.svg" type="image/svg+xml">\n'
        '<link rel="apple-touch-icon" href="apple-touch-icon.png">\n<link rel="manifest" href="site.webmanifest">\n'
        f'<meta name="theme-color" content="{INK}">\n')


if __name__ == "__main__":
    main()
