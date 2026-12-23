"""Segment effects that the app draws on a follower light over LAN."""
import math

EFFECTS = {
    "sweep-down": "Top to bottom",
    "sweep-up": "Bottom to top",
    "fade": "Fade in and out",
    "mix": "Mix palette",
}
PASS_SECONDS = 2.0
BAND_SEGMENTS = 3
OFF = (0, 0, 0)


def _rgb(color):
    value = int(color[1:], 16)
    return value >> 16, (value >> 8) & 255, value & 255


def _scale(rgb, level):
    return tuple(round(c * level) for c in rgb)


def effect_frame(effect, colors, count, elapsed):
    """Return one RGB tuple per segment for `elapsed` seconds into the effect."""
    palette = [_rgb(c) for c in colors]
    passes, progress = divmod(elapsed / PASS_SECONDS, 1)
    color = palette[int(passes) % len(palette)]
    if effect in ("sweep-down", "sweep-up"):
        head = progress * (count + BAND_SEGMENTS)
        frame = [color if head - BAND_SEGMENTS <= i < head else OFF for i in range(count)]
        return frame if effect == "sweep-down" else frame[::-1]
    if effect == "fade":
        level = (1 - math.cos(2 * math.pi * progress)) / 2
        return [_scale(palette[i % len(palette)], level) for i in range(count)]
    if effect == "mix":
        return [palette[(i + int(passes)) % len(palette)] for i in range(count)]
    raise ValueError(f"Unknown effect {effect!r}")


# Block effects color whole blocks of strands (segments) with one command per color.
# Lights such as the icicles fall behind if they get more than a few commands a second.
BLOCK_EFFECTS = {
    "blocks-right": "Left to right",
    "blocks-left": "Right to left",
    "blocks-mix": "Mix palette",
}
BLOCK_STEP_SECONDS = {"blocks-right": 2.0, "blocks-left": 2.0, "blocks-mix": 4.5}
BAND_BLOCKS = 2


def effect_metadata():
    """Timing, geometry and help for the same effects that drive LAN output."""
    descriptions = {
        "sweep-down": "Moves a band of color from top to bottom in {seconds} seconds.",
        "sweep-up": "Moves a band of color from bottom to top in {seconds} seconds.",
        "fade": "Brightens and dims the colors together every {seconds} seconds.",
        "mix": "Shifts colors by one segment every {seconds} seconds.",
        "blocks-right": "Moves right by one block of strands every {seconds} seconds.",
        "blocks-left": "Moves left by one block of strands every {seconds} seconds.",
        "blocks-mix": "Shifts colors by one block of strands every {seconds} seconds.",
    }
    result = {}
    for key in (*EFFECTS, *BLOCK_EFFECTS):
        seconds = BLOCK_STEP_SECONDS.get(key, PASS_SECONDS)
        result[key] = {
            "seconds": seconds,
            "band": BAND_BLOCKS if key in BLOCK_EFFECTS else BAND_SEGMENTS,
            "description": descriptions[key].format(seconds=f"{seconds:g}"),
        }
    return result


def block_frame(effect, colors, count, step):
    """Return one RGB tuple per block for step number `step` of the effect."""
    palette = [_rgb(c) for c in colors]
    passes, pos = divmod(step, count)
    if effect in ("blocks-right", "blocks-left"):
        band = palette[passes % len(palette)]
        rest = palette[(passes + 1) % len(palette)] if len(palette) > 1 else OFF
        frame = [band if (i - pos) % count < BAND_BLOCKS else rest for i in range(count)]
        return frame if effect == "blocks-right" else frame[::-1]
    if effect == "blocks-mix":
        return [palette[(i + step) % len(palette)] for i in range(count)]
    raise ValueError(f"Unknown block effect {effect!r}")
