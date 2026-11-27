"""
Generates every app icon IRIS needs (PWA + Windows .exe) from one design,
so the phone home-screen icon, the Chromebook app-launcher icon, and the
Windows taskbar icon all look like the same product.

Design: a mechanical aperture/iris (fitting, given the name) around a
molten gold core — same visual language as the desktop app's animated
orb, but as a single crisp, static mark. Rendered at 4x and downsampled
with LANCZOS for clean anti-aliased edges — PIL's own draw calls have no
anti-aliasing on their own, so this step is what keeps it from looking
jagged/amateur at small sizes.

Run:  python gen_icons.py
"""
import math
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

GOLD    = (232, 184, 75)
BRONZE  = (201, 114, 44)
DEEPBG  = (10, 8, 6)
HILITE  = (255, 246, 221)

SS = 4  # supersampling factor — render this many times larger, then shrink


def radial_gradient(size, center, inner_color, outer_color, inner_r, outer_r):
    """Smooth vectorized radial gradient — far cleaner than stacking flat
    PIL circles, and fast even at supersampled resolution."""
    y, x = np.ogrid[:size, :size]
    cx, cy = center
    dist = np.sqrt((x - cx) ** 2 + (y - cy) ** 2)
    t = np.clip((dist - inner_r) / max(outer_r - inner_r, 1), 0, 1)
    out = np.zeros((size, size, 3), dtype=np.float32)
    for i in range(3):
        out[..., i] = inner_color[i] * (1 - t) + outer_color[i] * t
    return out, dist


def draw_blade(draw, cx, cy, r_in, r_out, angle_deg, width_deg, color):
    """One aperture blade, as a filled polygon arc-segment."""
    a0 = math.radians(angle_deg - width_deg / 2)
    a1 = math.radians(angle_deg + width_deg / 2)
    steps = 6
    pts = []
    for i in range(steps + 1):
        a = a0 + (a1 - a0) * i / steps
        pts.append((cx + r_out * math.cos(a), cy + r_out * math.sin(a)))
    for i in range(steps + 1):
        a = a1 - (a1 - a0) * i / steps
        pts.append((cx + r_in * math.cos(a), cy + r_in * math.sin(a)))
    draw.polygon(pts, fill=color)


def make_icon(canvas_size, safe_zone=1.0, opaque_bg=None):
    """safe_zone < 1.0 shrinks the artwork inward (for maskable icons,
    which Android/ChromeOS may crop to a circle/squircle — anything near
    the edge would get clipped, so important content stays in the
    center safe zone and only the background fills all the way out)."""
    S = canvas_size * SS
    cx = cy = S / 2
    R = (S / 2) * 0.92 * safe_zone

    # ---- background ----
    bg = Image.new("RGB", (S, S), DEEPBG)
    if opaque_bg is None:
        # transparent-capable version: soft dark vignette, alpha added later
        grad, dist = radial_gradient(S, (cx, cy), (26, 20, 12), DEEPBG, 0, S * 0.65)
        bg = Image.fromarray(grad.astype("uint8"), "RGB")
    img = bg.convert("RGBA")
    draw = ImageDraw.Draw(img, "RGBA")

    # ---- outer bezel ring ----
    bez_r = R * 0.97
    draw.ellipse([cx - bez_r, cy - bez_r, cx + bez_r, cy + bez_r],
                 outline=(74, 58, 28, 255), width=int(S * 0.012))

    # ---- aperture blades (12, alternating gold/bronze like the desktop orb) ----
    n_blades = 12
    r_out = R * 0.90
    r_in = R * 0.62
    for i in range(n_blades):
        angle = i * (360 / n_blades)
        color = (*GOLD, 255) if i % 2 == 0 else (*BRONZE, 255)
        draw_blade(draw, cx, cy, r_in, r_out, angle, 360 / n_blades * 0.62, color)

    # thin radiating ticks between blades for extra technical detail
    for i in range(n_blades):
        angle = math.radians(i * (360 / n_blades) + (360 / n_blades) / 2)
        x0, y0 = cx + r_in * 0.94 * math.cos(angle), cy + r_in * 0.94 * math.sin(angle)
        x1, y1 = cx + r_out * 1.02 * math.cos(angle), cy + r_out * 1.02 * math.sin(angle)
        draw.line([(x0, y0), (x1, y1)], fill=(74, 58, 28, 180), width=max(1, int(S * 0.003)))

    # ---- molten core (smooth gradient, supersampled) ----
    core_r = r_in * 0.92
    core_grad, core_dist = radial_gradient(
        S, (cx, cy), HILITE, GOLD, 0, core_r * 0.9)
    core_img = Image.fromarray(core_grad.astype("uint8"), "RGB").convert("RGBA")
    core_mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(core_mask).ellipse(
        [cx - core_r, cy - core_r, cx + core_r, cy + core_r], fill=255)
    core_mask = core_mask.filter(ImageFilter.GaussianBlur(S * 0.004))
    img.paste(core_img, (0, 0), core_mask)

    # soft outer glow bloom around the whole core
    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow)
    glow_r = core_r * 1.7
    gdraw.ellipse([cx - glow_r, cy - glow_r, cx + glow_r, cy + glow_r],
                  fill=(*GOLD, 90))
    glow = glow.filter(ImageFilter.GaussianBlur(S * 0.05))
    img = Image.alpha_composite(img, glow)
    draw = ImageDraw.Draw(img, "RGBA")

    # bright specular highlight (small offset dot — reads as "glossy gem")
    hi_r = core_r * 0.16
    hx, hy = cx - core_r * 0.32, cy - core_r * 0.34
    draw.ellipse([hx - hi_r, hy - hi_r, hx + hi_r, hy + hi_r], fill=(*HILITE, 230))

    if opaque_bg is not None:
        flat = Image.new("RGB", (S, S), opaque_bg)
        flat.paste(img, (0, 0), img.split()[3])
        img = flat.convert("RGBA")

    return img.resize((canvas_size, canvas_size), Image.LANCZOS)


def save(img, path):
    img.save(path)
    print("wrote", path, img.size)


if __name__ == "__main__":
    import os
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web", "icons")
    os.makedirs(out, exist_ok=True)

    # "any" purpose — full-bleed artwork, used for favicon/browser/desktop
    save(make_icon(192), f"{out}/icon-192.png")
    save(make_icon(512), f"{out}/icon-512.png")

    # "maskable" purpose — content kept inside a safe zone since Android/
    # ChromeOS may crop these to a circle or rounded square
    save(make_icon(192, safe_zone=0.72), f"{out}/icon-192-maskable.png")
    save(make_icon(512, safe_zone=0.72), f"{out}/icon-512-maskable.png")

    # iOS home screen — must be fully opaque, iOS rounds the corners itself
    save(make_icon(180, safe_zone=0.86, opaque_bg=DEEPBG), f"{out}/apple-touch-icon.png")

    # browser tab favicon — small, so keep it simple/bold
    save(make_icon(32, safe_zone=0.92), f"{out}/favicon-32.png")

    print("Done. Also regenerate iris_icon.ico separately for the Windows build.")
