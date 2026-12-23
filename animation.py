"""Extract an editable color timeline without changing a Govee scene."""
from bisect import bisect_right
from colorsys import hsv_to_rgb, rgb_to_hsv
from functools import cache
from math import dist, exp
import re
import time

MAX_MEDIA_BYTES = 64 * 1024 * 1024
MAX_DURATION_MS = 60_000
CUE_MS = 250
MAX_FRAMES = 3_600
MAX_ANALYSIS_SECONDS = 90
MAX_PIXELS = 8_500_000
MAX_PALETTE = 12  # older saved timelines have up to this many
SUGGESTED_COLORS = 6
VIDEO_FRAME_MS = 125
FRAME_PX = 192
# Colors closer than this (OKLab distance) look the same on the lights, so the palette keeps one.
SAME_COLOR_DISTANCE = .11
MIN_COLOR_SHARE = .03
# Videos of real lights: the LED centers are overexposed, and the wall and floor around them are lit.
# Keep only the fully bright LED centers and the colored glow next to them.
LED_FRAME_PX = 640
LED_CORE_LEVEL = 245
LED_GLOW_LEVEL = 160
LED_GLOW_REACH_PX = 2
LED_WHITE_CLEARANCE_PX = 3
# Cameras show yellow and green LEDs with a pale glow, and white LEDs with a pale blue glow.
LED_GLOW_SATURATION = 180
LED_PALE_GLOW_SATURATION = 60
LED_PALE_GLOW_HUES = range(45, 150)
# The camera also washes out the glow, so show a color at least this saturated.
LED_MIN_SATURATION = .7
# LEDs fill this part of a video of real lights. Outside it, the video is dim, or it is artwork.
LED_COVERAGE = (.002, .2)
# iPhones record HDR video: the HLG brightness curve with BT.2020 colors. Normal white is at this level.
HLG_TRANSFER = 18
HLG_WHITE = .265
BLACK = "#000000"


class AnalysisUnavailable(RuntimeError):
    pass


def parse_color(text):
    text = str(text).strip().lstrip("#")
    if not re.fullmatch(r"[0-9A-Fa-f]{6}", text):
        raise ValueError(f"Invalid color {text!r}")
    return "#" + text.upper()


def validate_timeline(timeline):
    if not isinstance(timeline, dict):
        raise ValueError("Invalid color timeline")
    duration = timeline.get("duration_ms")
    cues = timeline.get("cues")
    palette = timeline.get("palette")
    if (type(duration) is not int or not 1 <= duration <= MAX_DURATION_MS
            or not isinstance(cues, list) or not 1 <= len(cues) <= MAX_DURATION_MS // CUE_MS
            or not isinstance(palette, list) or not 1 <= len(palette) <= MAX_PALETTE):
        raise ValueError("Invalid color timeline length or palette")
    parsed = []
    for cue in cues:
        if not isinstance(cue, dict):
            raise ValueError("Invalid color cue")
        at = cue.get("at_ms")
        colors = cue.get("colors")
        earliest = parsed[-1]["at_ms"] + CUE_MS if parsed else 0
        if (type(at) is not int or not earliest <= at < duration or at % CUE_MS
                or (not parsed and at != 0) or not isinstance(colors, list) or len(colors) != 4):
            raise ValueError("Invalid color cue time or colors")
        parsed.append({"at_ms": at, "colors": [parse_color(c) for c in colors]})
    return {"duration_ms": duration, "cues": parsed, "palette": [parse_color(c) for c in palette]}


def cue_at(timeline, elapsed_ms):
    position = elapsed_ms % timeline["duration_ms"]
    cues = timeline["cues"]
    return cues[bisect_right([cue["at_ms"] for cue in cues], position) - 1]


def _check_size(width, height):
    if width < 1 or height < 1 or width * height > MAX_PIXELS:
        raise ValueError("The clip resolution is not supported. Use 4K or smaller.")


def _gif_frames(media, image_module):
    with image_module.open(media, formats=["GIF"]) as source:
        _check_size(*source.size)
        at = 0
        for index in range(MAX_FRAMES + 1):
            try:
                source.seek(index)
            except EOFError:
                return
            duration = max(10, source.info.get("duration") or 100)
            frame = source.copy()
            frame.thumbnail((192, 192), image_module.Resampling.NEAREST)
            rgba = frame.convert("RGBA")
            image = image_module.new("RGB", rgba.size)
            image.paste(rgba, mask=rgba.getchannel("A"))
            yield at, at + duration, image
            at += duration


@cache
def _hlg_to_srgb():
    from PIL import ImageFilter

    def convert(*hlg):
        r, g, b = ((c * c / 3 if c <= .5 else (exp((c - .5599) / .1788) + .2847) / 12) / HLG_WHITE for c in hlg)
        linear = (1.6605 * r - .5876 * g - .0728 * b, -.1246 * r + 1.1329 * g - .0083 * b,
                  -.0182 * r - .1006 * g + 1.1187 * b)
        return tuple(12.92 * c if c <= .0031 else 1.055 * c ** (1 / 2.4) - .055
                     for c in (min(1, max(0, c)) for c in linear))

    return ImageFilter.Color3DLUT.generate(33, convert)


def _video_frames(media, container, size):
    try:
        import av
    except ImportError as err:
        raise AnalysisUnavailable("Video analysis requires PyAV. See the app README.") from err
    try:
        options = {"enable_drefs": "0"} if container == "mov" else {}
        with av.open(media, format=container, options=options) as clip:
            if not clip.streams.video:
                raise ValueError("This file has no video track.")
            stream = clip.streams.video[0]
            stream.codec_context.thread_type = "AUTO"
            _check_size(stream.codec_context.width, stream.codec_context.height)
            if stream.duration and stream.time_base and stream.duration * stream.time_base > 60:
                raise ValueError("Trim the clip to one full loop of 60 seconds or less.")
            interval = max(1, round(1_000 / stream.average_rate)) if stream.average_rate else 33
            starting_pts = None
            previous = None
            for frame in clip.decode(stream):
                if frame.time is not None:
                    if starting_pts is None:
                        starting_pts = frame.time - ((previous[0] + interval) / 1_000 if previous else 0)
                    at = round((frame.time - starting_pts) * 1_000)
                else:
                    at = previous[0] + interval if previous else 0
                if previous and 0 < at - previous[0] < VIDEO_FRAME_MS:
                    continue
                if previous:
                    if at < previous[0]:
                        raise ValueError("This video has out-of-order frame times.")
                    if at == previous[0]:
                        continue
                    interval = at - previous[0]
                    yield previous[0], at, previous[1]
                _check_size(frame.width, frame.height)
                scale = min(1, size / max(frame.width, frame.height))
                image = frame.reformat(width=max(1, round(frame.width * scale)),
                                       height=max(1, round(frame.height * scale)),
                                       format="rgb24").to_image()
                if frame.color_trc == HLG_TRANSFER:
                    image = image.filter(_hlg_to_srgb())
                if frame.rotation:
                    image = image.rotate(frame.rotation, expand=True)
                frame_ms = round(frame.duration * frame.time_base * 1_000) if frame.duration and frame.time_base else 0
                previous = at, image, frame_ms
            if previous:
                yield previous[0], previous[0] + (previous[2] or interval), previous[1]
    except av.FFmpegError as err:
        raise ValueError("Could not decode this video. Use a valid MP4, MOV, or WebM clip.") from err


def save_clip(media, target):
    """Copies the clip's video track to `target` without re-encoding.

    Browser recordings are written in pieces and often state only the first piece's length,
    so a player can't seek past it. The new file states the full length.
    """
    import av
    options = {"movflags": "+faststart"} if target.suffix == ".mp4" else {}
    with av.open(media) as clip, av.open(str(target), "w", options=options) as out:
        if not clip.streams.video:
            raise ValueError("This file has no video track.")
        source = clip.streams.video[0]
        stream = out.add_stream_from_template(source)
        for packet in clip.demux(source):
            if packet.dts is None:
                continue
            packet.stream = stream
            out.mux(packet)


def _over(channel, level):
    return channel.point(lambda v: 255 if v >= level else 0)


def _near(mask, reach):
    """Grow a black and white mask. Much faster than MaxFilter, with the same result."""
    from PIL import ImageFilter
    return _over(mask.filter(ImageFilter.BoxBlur(reach)), 1)


def _min_glow_saturation(hue):
    return LED_PALE_GLOW_SATURATION if hue * 360 // 256 in LED_PALE_GLOW_HUES else LED_GLOW_SATURATION


def _led_pixels(image):
    from PIL import Image, ImageChops
    hue, sat, value = image.convert("HSV").split()
    cores = _over(value, LED_CORE_LEVEL)
    colored = _over(ImageChops.subtract(sat, hue.point(_min_glow_saturation)), 1)
    glow = ImageChops.multiply(_near(cores, LED_GLOW_REACH_PX),
                               ImageChops.multiply(colored, _over(value, LED_GLOW_LEVEL)))
    # A center with no colored glow around it is a white LED.
    white = ImageChops.subtract(cores, _near(glow, LED_WHITE_CLEARANCE_PX))
    leds = Image.new("RGB", image.size)
    leds.paste(image, mask=glow)
    leds.paste("white", mask=white)
    return leds


def _led_color(color):
    """The color as an LED shows it: full brightness, without the white that the camera adds."""
    hue, sat, _ = rgb_to_hsv(*_channels(color))
    return _hex(hsv_to_rgb(hue, max(sat, LED_MIN_SATURATION) if sat >= .18 else 0, 1))


def _channels(color):
    return [int(color[k:k + 2], 16) / 255 for k in (1, 3, 5)]


def _hex(channels):
    return "#" + "".join(f"{round(c * 255):02X}" for c in channels)


def _oklab(color):
    r, g, b = (c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in _channels(color))
    l, m, s = ((.4122 * r + .5363 * g + .0515 * b) ** (1 / 3), (.2119 * r + .6807 * g + .1074 * b) ** (1 / 3),
               (.0883 * r + .2817 * g + .6300 * b) ** (1 / 3))
    return (.2105 * l + .7936 * m - .0041 * s, 1.9780 * l - 2.4286 * m + .4506 * s,
            .0259 * l + .7828 * m - .8087 * s)


def _distinct(ranked):
    """Join (share, color) pairs that look the same, strongest first, and drop traces of color."""
    found = []
    for share, color in sorted(ranked, reverse=True):
        lab = _oklab(color)
        same = next((entry for entry in found if dist(entry[2], lab) < SAME_COLOR_DISTANCE), None)
        if same:
            same[0] += share
        else:
            found.append([share, color, lab])
    found.sort(reverse=True)
    return [color for share, color, _ in found if share >= MIN_COLOR_SHARE][:SUGGESTED_COLORS] or [found[0][1]]


def _tones(image, threshold):
    # Group neighboring RGB values by hue. Prefer lit pixels over the background.
    indexed = image.quantize(colors=32)
    palette = indexed.getpalette()
    tones = {}
    for count, index in indexed.getcolors():
        rgb = tuple(palette[3 * index:3 * index + 3])
        hue, sat, value = rgb_to_hsv(*(c / 255 for c in rgb))
        if value < threshold or (sat < .18 and value < .48):
            continue
        key = round(hue * 24) % 24 if sat >= .18 else 24
        weight = count * value * (.5 + sat)
        total, strongest, color = tones.get(key, (0, 0, BLACK))
        if weight > strongest:
            strongest, color = weight, "#%02X%02X%02X" % rgb
        tones[key] = (total + weight, strongest, color)
    return tones


def _summarize(image, threshold):
    width, height = image.size
    zones = [_tones(image.crop((i * width // 3, 0, (i + 1) * width // 3, height)), threshold)
             if (i + 1) * width // 3 > i * width // 3 else {} for i in range(3)]
    merged = {}
    for zone in zones:
        for key, (weight, strongest, color) in zone.items():
            total, best, prior = merged.get(key, (0, 0, BLACK))
            merged[key] = (total + weight, max(best, strongest), color if strongest > best else prior)
    return [max(tones.values(), default=(0, 0, BLACK))[2] for tones in [merged, *zones]], merged


def analyze(media, camera=False):
    """Find the colors over time. A camera clip shows LEDs; another video can also be a screen recording."""
    try:
        from PIL import Image
    except ImportError as err:
        raise AnalysisUnavailable("Media analysis requires Pillow. See the app README.") from err

    signature = media.read(12)
    media.seek(0)
    deadline = time.monotonic() + MAX_ANALYSIS_SECONDS
    if signature[:6] in (b"GIF87a", b"GIF89a"):
        timeline = _read_colors(_gif_frames(media, Image), .07, deadline)
    else:
        # Browsers record camera video as WebM (a Matroska file) or MP4.
        webm = signature[:4] == b"\x1a\x45\xdf\xa3"
        if not webm and signature[4:8] not in (b"ftyp", b"moov", b"mdat", b"wide", b"free"):
            raise ValueError("Choose an animated GIF, MP4, MOV, or WebM file.")
        container = "matroska" if webm else "mov"
        timeline = _read_colors(_video_frames(media, container, LED_FRAME_PX), .31, deadline,
                                coverage=(0, 1) if camera else LED_COVERAGE)
        if not timeline and not camera:
            media.seek(0)
            timeline = _read_colors(_video_frames(media, container, FRAME_PX), .31, deadline)
    if not timeline:
        raise ValueError("No lit colors found. Use the original GIF or a video that fills the frame with the net.")
    return validate_timeline(timeline)


def _read_colors(frames, threshold, deadline, coverage=None):
    """Returns the timeline, or None if no frame has a lit color.

    With `coverage`, read only the LEDs, and return None if they fill less or more of the video than that.
    """
    from PIL import Image, UnidentifiedImageError
    buckets = {}
    palette = {}
    duration = 0
    leds = coverage is not None
    covered = pixels = 0
    try:
        for index, (start, end, image) in enumerate(frames):
            if end > MAX_DURATION_MS:
                raise ValueError("Trim the clip to one full loop of 60 seconds or less.")
            if index >= MAX_FRAMES or time.monotonic() > deadline:
                raise ValueError("This clip takes too long to analyze. Use a shorter or smaller clip.")
            duration = end
            if leds:
                image = _led_pixels(image)
                pixels += image.width * image.height
                covered += image.width * image.height - image.convert("L").histogram()[0]
            colors, hues = _summarize(image, threshold)
            weight = sum(tone[0] for tone in hues.values())
            for key, (strength, _, color) in hues.items():
                # Rank by the color's strongest appearance, rather than total time,
                # so a short accent can appear in the clip palette. A video of real lights
                # also catches stray light, so there the total time decides.
                peak = strength / weight
                rank, best, prior = palette.get(key, (0, 0, BLACK))
                if peak > best:
                    best, prior = peak, color
                palette[key] = (rank + strength if leds else best), best, prior
            for at in range(start // CUE_MS * CUE_MS, end, CUE_MS):
                overlap = min(at + CUE_MS, end) - max(at, start)
                if overlap > buckets.get(at, (0, []))[0]:
                    buckets[at] = overlap, colors
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as err:
        raise ValueError("Could not read the animation. Check that the file is intact.") from err
    finally:
        frames.close()

    if not palette or leds and not coverage[0] <= covered / pixels <= coverage[1]:
        return None
    shown = _led_color if leds else str
    cues = []
    for at, (_, colors) in sorted(buckets.items()):
        colors = [color if color == BLACK else shown(color) for color in colors]
        if not cues or cues[-1]["colors"] != colors:
            cues.append({"at_ms": at, "colors": colors})
    total = sum(rank for rank, *_ in palette.values()) if leds else 1
    return {"duration_ms": duration, "cues": cues,
            "palette": _distinct((rank / total, shown(color)) for rank, _, color in palette.values())}
