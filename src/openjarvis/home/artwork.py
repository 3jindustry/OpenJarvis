"""The Jarvis rings, shared by the icon and the chat window."""

from __future__ import annotations

from PIL import Image, ImageDraw, ImageFilter

COLORS = {
    "on": (64, 200, 255),
    "listening": (72, 226, 140),
    "waiting": (255, 176, 32),
    "stopped": (255, 72, 72),
}


def draw_icon(state: str = "on", size: int = 64, turn: float = 0) -> Image.Image:
    """Draw glowing rings around a bright core; the color tells the state.

    ``turn`` rotates the outer ring, in degrees. It repeats every 120.
    """
    scale = 4 if size <= 256 else 2
    full = size * scale
    color = COLORS[state]
    center = full / 2

    def box(radius: float) -> list[float]:
        r = radius * full
        return [center - r, center - r, center + r, center + r]

    rings = Image.new("RGBA", (full, full), (0, 0, 0, 0))
    draw = ImageDraw.Draw(rings)
    for start in (-80, 40, 160):
        first = start + turn
        draw.arc(box(0.47), first, first + 95, fill=color, width=round(full * 0.07))
    draw.arc(box(0.33), 0, 360, fill=color, width=round(full * 0.045))
    draw.ellipse(box(0.17), fill=color)
    draw.ellipse(box(0.10), fill=(255, 255, 255))

    image = Image.new("RGBA", (full, full), (0, 0, 0, 0))
    ImageDraw.Draw(image).ellipse(box(0.5), fill=(6, 18, 34, 255))
    glow = rings.filter(ImageFilter.GaussianBlur(full * 0.04))
    image.alpha_composite(glow)
    image.alpha_composite(glow)
    image.alpha_composite(rings)
    return image.resize((size, size), Image.Resampling.LANCZOS)


__all__ = ["COLORS", "draw_icon"]
