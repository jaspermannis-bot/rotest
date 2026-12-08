"""Original RoTest art drawn with Pillow: gradients, shapes, text. No network, no avatars/icons."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any, Iterable

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
FONTS = ASSETS / "fonts"

BG_TOP, BG_BOTTOM = (30, 31, 34), (43, 45, 49)
ORANGE, YELLOW, WHITE, GREY = (245, 166, 35), (255, 214, 64), (240, 240, 240), (170, 172, 178)
ACCENTS = {
    "instant": ((245, 120, 35), "INSTANT TEST", "Start as soon as staff accept"),
    "scheduled": ((245, 166, 35), "SCHEDULED TEST", "Pick a slot, we bring the testers"),
    "vip": ((190, 120, 255), "VIP TEST", "3-10 hand-picked testers · 750+ Robux each"),
    "payouts": ((87, 200, 120), "PAYOUTS", "Paid in full, at once"),
    "blacklist": ((230, 70, 70), "BLACKLIST", "30 days · volunteer tests cut it short"),
    "resume": ((90, 160, 255), "TESTER RÉSUMÉ", "Every verified test, in one place"),
    "board": ((245, 166, 35), "LIVE TEST BOARD", "Open tests · open slots · countdowns"),
    "spotlight": ((255, 214, 64), "TOP 5 TESTERS OF THE MONTH", "Last month's standouts"),
}


def font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    path = FONTS / ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf")
    try:
        return ImageFont.truetype(str(path), size)
    except OSError:
        return ImageFont.load_default(size)


def _canvas(w: int, h: int, accent: tuple[int, int, int] = ORANGE) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    img = Image.new("RGB", (w, h), BG_TOP)
    d = ImageDraw.Draw(img)
    for y in range(h):  # vertical gradient
        t = y / max(1, h - 1)
        d.line([(0, y), (w, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(BG_TOP, BG_BOTTOM)))
    for i, r in enumerate((h * 0.9, h * 0.6, h * 0.35)):  # soft accent circles on the right
        c = tuple(int(BG_BOTTOM[k] + (accent[k] - BG_BOTTOM[k]) * (0.12 + 0.08 * i)) for k in range(3))
        cx, cy = w - h * 0.35, h * 0.5
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=c)
    d.rectangle([0, 0, w, 8], fill=ORANGE)  # orange/yellow bar strip like the panels
    d.rectangle([0, 8, w, 12], fill=YELLOW)
    return img, d


def _png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def banner(kind: str, w: int = 960, h: int = 240) -> bytes:
    accent, title, sub = ACCENTS[kind]
    img, d = _canvas(w, h, accent)
    d.rounded_rectangle([40, 60, 52, h - 50], radius=6, fill=accent)
    d.text((76, 62), title, font=font(54, True), fill=WHITE)
    d.text((78, 136), sub, font=font(26), fill=GREY)
    d.text((78, h - 52), "RoTest", font=font(22, True), fill=ORANGE)
    return _png(img)


def ensure_banner(kind: str, directory: Path | None = None) -> Path:
    """Render once, then reuse the cached file."""
    directory = directory or ASSETS / "banners"
    path = directory / f"{kind}.png"
    if not path.exists():
        directory.mkdir(parents=True, exist_ok=True)
        path.write_bytes(banner(kind))
    return path


def _stat(d: ImageDraw.ImageDraw, x: int, y: int, label: str, value: str) -> None:
    d.rounded_rectangle([x, y, x + 200, y + 96], radius=14, fill=(54, 57, 63))
    d.text((x + 16, y + 10), label.upper(), font=font(16, True), fill=GREY)
    d.text((x + 16, y + 40), value, font=font(34, True), fill=WHITE)


def profile_card(name: str, stats: dict[str, Any], badges: Iterable[str] = ()) -> bytes:
    w, h = 960, 400
    img, d = _canvas(w, h)
    initial = (name[:1] or "?").upper()
    d.ellipse([40, 44, 140, 144], fill=ORANGE)  # monogram, never the user's avatar
    d.text((90, 94), initial, font=font(54, True), fill=BG_TOP, anchor="mm")
    d.text((164, 52), name[:28], font=font(44, True), fill=WHITE)
    d.text((166, 108), "RoTest tester profile", font=font(22), fill=GREY)
    pos = stats.get("position")
    for i, (label, value) in enumerate((
        ("Tests", str(stats.get("tests", 0))),
        ("Robux earned", str(stats.get("earned", 0))),
        ("Best streak", f"{stats.get('streak', 0)}d"),
        ("Leaderboard", f"#{pos}" if pos else "—"),
    )):
        _stat(d, 40 + i * 222, 170, label, value)
    plats = ", ".join(stats.get("platforms") or []) or "—"
    d.text((40, 296), f"Platforms: {plats}", font=font(24), fill=WHITE)
    b = list(badges)
    d.text((40, 336), f"Achievements: {len(b)}" + (f" · {', '.join(b[:4])}" if b else ""), font=font(20), fill=YELLOW)
    return _png(img)


def spotlight_card(month_label: str, entries: list[tuple[str, int, int]]) -> bytes:
    """entries: (display name, tests, robux) best first."""
    w, h = 960, 420
    img, d = _canvas(w, h, YELLOW)
    d.text((40, 36), "TOP 5 TESTERS OF THE MONTH", font=font(36, True), fill=WHITE)
    d.text((42, 92), month_label, font=font(24), fill=GREY)
    medals = (YELLOW, (200, 200, 210), (205, 127, 50))
    for i, (name, tests, robux) in enumerate(entries[:5]):
        y = 140 + i * 52
        d.ellipse([40, y, 80, y + 40], fill=medals[i] if i < 3 else (90, 92, 98))
        d.text((60, y + 20), str(i + 1), font=font(22, True), fill=BG_TOP, anchor="mm")
        d.text((100, y + 4), name[:26], font=font(28, True), fill=WHITE)
        d.text((560, y + 8), f"{tests} tests · {robux} Robux", font=font(24), fill=GREY)
    if not entries:
        d.text((40, 160), "No completed tests last week.", font=font(28), fill=GREY)
    return _png(img)


def badge(label: str, color: tuple[int, int, int] = ORANGE, size: int = 128) -> bytes:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse([4, 4, size - 4, size - 4], fill=color + (255,))
    d.ellipse([14, 14, size - 14, size - 14], fill=BG_BOTTOM + (255,))
    words = label.split()
    text = "\n".join([" ".join(words[:2]), " ".join(words[2:])]).strip() if len(words) > 2 else label
    d.multiline_text((size / 2, size / 2), text, font=font(16, True), fill=WHITE, anchor="mm", align="center")
    return _png(img)


def ensure_badge(key: str, label: str, color: tuple[int, int, int] = ORANGE, directory: Path | None = None) -> Path:
    directory = directory or ASSETS / "badges"
    path = directory / f"{key}.png"
    if not path.exists():
        directory.mkdir(parents=True, exist_ok=True)
        path.write_bytes(badge(label, color))
    return path
