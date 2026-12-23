"""生成原创演示素材并打包用于平台验收的展示页样本。

图片由 Pillow + NumPy 现场绘制，BGM 由 NumPy 合成后经 FFmpeg 编码成 MP3。
不下载任何外部图片、字体或音乐；样本页面是独立站点，不依赖平台服务器。
"""

from __future__ import annotations

import math
import os
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import wave
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter


ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "fixtures" / "xingye"
SAMPLES = ROOT / "samples"
ASSETS = SRC / "assets"
IMAGES = ASSETS / "images"
AUDIO = ASSETS / "audio"
MAX_IMAGE_BYTES = 250 * 1024


def rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return tuple(int(value[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def gradient(width: int, height: int, stops: list[tuple[float, str]]) -> np.ndarray:
    ys = np.linspace(0, 1, height)
    positions = [item[0] for item in stops]
    colors = np.array([rgb(item[1]) for item in stops], dtype=np.float64)
    column = np.stack([np.interp(ys, positions, colors[:, c]) for c in range(3)], axis=1)
    return np.repeat(column[:, None, :], width, axis=1)


def add_radial_glow(
    canvas: np.ndarray,
    cx: float,
    cy: float,
    rx: float,
    ry: float,
    color: tuple[int, int, int],
    strength: float,
    power: float = 2.0,
) -> None:
    height, width = canvas.shape[:2]
    yy, xx = np.ogrid[:height, :width]
    distance = ((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2
    mask = np.clip(1.0 - distance, 0.0, 1.0) ** power
    canvas += mask[..., None] * np.array(color, dtype=np.float64) * strength


def add_grain(image: Image.Image, sigma: float = 2.1, seed: int = 1) -> Image.Image:
    rng = np.random.default_rng(seed)
    array = np.asarray(image.convert("RGB"), dtype=np.float64)
    noise = rng.normal(0.0, sigma, size=(array.shape[0], array.shape[1], 1))
    array = np.clip(array + noise, 0, 255).astype(np.uint8)
    return Image.fromarray(array, "RGB")


def composite(base: Image.Image, layer: Image.Image) -> Image.Image:
    return Image.alpha_composite(base.convert("RGBA"), layer.convert("RGBA")).convert("RGB")


def draw_sparkle(draw: ImageDraw.ImageDraw, x: int, y: int, size: int, fill: tuple[int, ...]) -> None:
    draw.line((x - size, y, x + size, y), fill=fill, width=1)
    draw.line((x, y - size, x, y + size), fill=fill, width=1)
    draw.ellipse((x - 1, y - 1, x + 1, y + 1), fill=fill)


def save_webp(image: Image.Image, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    for quality in (88, 85, 82, 78, 74, 70, 66, 62, 58):
        image.save(path, "WEBP", quality=quality, method=6)
        if path.stat().st_size <= MAX_IMAGE_BYTES:
            return
    raise RuntimeError(f"{path.name} 无法压到 250 KB 内")


def make_cover() -> None:
    width, height = 1200, 900
    canvas = gradient(
        width,
        height,
        [(0, "#06081d"), (0.31, "#11143b"), (0.56, "#29245e"), (0.71, "#77477a"), (0.81, "#d27a75"), (0.885, "#48285c"), (1, "#07091d")],
    )
    add_radial_glow(canvas, 845, 350, 470, 350, (255, 171, 118), 0.54, 2.1)
    add_radial_glow(canvas, 820, 390, 250, 235, (255, 228, 165), 0.27, 2.4)
    add_radial_glow(canvas, 190, 760, 520, 280, (95, 56, 142), 0.35, 1.8)
    base = Image.fromarray(np.clip(canvas, 0, 255).astype(np.uint8), "RGB")

    rng = random.Random(20261221)
    stars = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(stars)
    for _ in range(150):
        x = rng.randrange(12, width - 12)
        y = rng.randrange(20, 610)
        radius = rng.choice([0.7, 0.8, 0.9, 1.1, 1.4, 1.8])
        alpha = rng.randrange(70, 210)
        color = rng.choice([(255, 238, 197), (211, 225, 255), (255, 201, 173)])
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=color + (alpha,))
    for x, y, size in [(248, 142, 7), (414, 95, 5), (717, 118, 6), (1036, 180, 6), (1126, 90, 4), (605, 224, 4), (95, 360, 4)]:
        draw_sparkle(draw, x, y, size, (255, 238, 197, 215))
    base = composite(base, stars)

    # Orbital rings behind the moon.
    rings = Image.new("RGBA", (800, 520), (0, 0, 0, 0))
    ring_draw = ImageDraw.Draw(rings)
    ring_draw.ellipse((30, 116, 770, 404), outline=(248, 231, 189, 92), width=2)
    ring_draw.ellipse((92, 154, 708, 366), outline=(248, 231, 189, 46), width=1)
    rings = rings.rotate(-17, expand=False, resample=Image.Resampling.BICUBIC)
    ring_layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ring_layer.paste(rings, (450, 90))
    base = composite(base, ring_layer)

    # Moon body with a soft spherical gradient.
    yy, xx = np.mgrid[0:height, 0:width]
    moon_cx, moon_cy, moon_r = 850.0, 350.0, 186.0
    dist = np.sqrt((xx - moon_cx) ** 2 + (yy - moon_cy) ** 2)
    mask = np.clip((moon_r - dist) / 4.0, 0.0, 1.0)
    shade = np.clip((xx - moon_cx) / moon_r * 0.34 + (yy - moon_cy) / moon_r * 0.25, -1, 1)
    moon_rgb = np.zeros((height, width, 4), dtype=np.float64)
    inner = np.array([255, 245, 207], dtype=np.float64)
    outer = np.array([229, 190, 124], dtype=np.float64)
    mix = np.clip(0.5 + shade * 0.9, 0, 1)[..., None]
    moon_rgb[..., :3] = inner * (1 - mix) + outer * mix
    moon_rgb[..., 3] = mask * 255
    base = composite(base, Image.fromarray(np.clip(moon_rgb, 0, 255).astype(np.uint8), "RGBA"))

    details = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    d = ImageDraw.Draw(details)
    for cx, cy, r, alpha in [(788, 302, 34, 26), (893, 402, 24, 22), (902, 271, 16, 18), (805, 434, 14, 16), (946, 340, 11, 14)]:
        d.ellipse((cx - r, cy - r * 0.78, cx + r, cy + r * 0.78), fill=(143, 104, 92, alpha))
    base = composite(base, details)

    # Layered night ridges.
    def ridge(baseline: float, amplitude: float, phase: float, color: str) -> None:
        layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        ld = ImageDraw.Draw(layer)
        points = [(0, height), (0, baseline)]
        for x in range(0, width + 12, 12):
            y = baseline + math.sin(x * 0.0057 + phase) * amplitude + math.sin(x * 0.013 + phase * 2.3) * amplitude * 0.36
            points.append((x, y))
        points += [(width, height)]
        ld.polygon(points, fill=rgb(color) + (255,))
        nonlocal base
        base = composite(base, layer)

    ridge(704, 25, 0.2, "#2a1d49")
    ridge(749, 36, 2.1, "#171635")
    ridge(798, 33, 4.0, "#0a0c23")
    ridge(855, 23, 5.4, "#07081a")

    lights = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ld = ImageDraw.Draw(lights)
    for x, y in [(581, 731), (591, 733), (606, 727), (876, 742), (1060, 725), (108, 725)]:
        ld.ellipse((x - 1.6, y - 1.6, x + 1.6, y + 1.6), fill=(255, 186, 119, 230))
    base = composite(base, lights)

    # One shooting star and a little arc of birds.
    accent = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ad = ImageDraw.Draw(accent)
    ad.line((493, 176, 584, 134), fill=(255, 236, 196, 190), width=2)
    ad.line((584, 134, 616, 121), fill=(255, 236, 196, 75), width=1)
    for x, y, s in [(612, 369, 10), (636, 359, 7), (656, 367, 5)]:
        ad.arc((x - s, y - s * 0.6, x + s, y + s * 0.8), start=204, end=336, fill=(20, 20, 52, 220), width=2)
    base = composite(base, accent)

    save_webp(add_grain(base, 1.9, 11), IMAGES / "cover.webp")


def make_field() -> None:
    width, height = 1100, 825
    canvas = gradient(width, height, [(0, "#10133e"), (0.52, "#25215b"), (1, "#482759")])
    add_radial_glow(canvas, 820, 222, 410, 370, (255, 130, 104), 0.26, 2.0)
    add_radial_glow(canvas, 120, 780, 480, 360, (74, 98, 176), 0.25, 1.8)
    base = Image.fromarray(np.clip(canvas, 0, 255).astype(np.uint8), "RGB")

    rng = random.Random(318)
    stars = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    sd = ImageDraw.Draw(stars)
    for _ in range(75):
        x = rng.randrange(15, width - 15)
        y = rng.randrange(15, 480)
        rr = rng.choice([0.7, 0.9, 1.2, 1.5])
        sd.ellipse((x - rr, y - rr, x + rr, y + rr), fill=(255, 238, 197, rng.randrange(70, 180)))
    for x, y, s in [(100, 112, 6), (302, 68, 4), (486, 160, 5), (1008, 620, 5)]:
        draw_sparkle(sd, x, y, s, (255, 238, 197, 200))
    base = composite(base, stars)

    rings = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    rd = ImageDraw.Draw(rings)
    center_x, center_y = 172, 694
    for index, radius in enumerate((62, 118, 177, 239, 304, 372, 445, 522, 602)):
        width_px = max(2, 15 - index * 2)
        alpha = max(38, 170 - index * 16)
        rd.ellipse(
            (center_x - radius, center_y - radius, center_x + radius, center_y + radius),
            outline=(248, 231, 189, alpha),
            width=width_px,
        )
    base = composite(base, rings)

    art = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ad = ImageDraw.Draw(art)
    # Dotted transit lines and a coral sun.
    for x in range(84, 660, 21):
        y = int(152 - (x - 84) * 0.12)
        ad.ellipse((x, y, x + 3, y + 3), fill=(248, 231, 189, 130))
    ad.ellipse((656, 62, 1046, 452), fill=(255, 143, 117, 255))
    ad.ellipse((607, 52, 1038, 483), outline=(248, 231, 189, 125), width=2)
    ad.arc((624, 74, 1022, 468), start=205, end=301, fill=(255, 225, 184, 175), width=7)
    ad.ellipse((712, 104, 760, 152), fill=(255, 225, 184, 58))
    ad.ellipse((905, 325, 954, 374), fill=(195, 86, 104, 75))

    # A cream streak crossing the record rings like a stylised sound wave.
    wave = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    wd = ImageDraw.Draw(wave)
    points = []
    for x in range(40, 680, 6):
        envelope = math.sin((x - 40) / 640 * math.pi)
        y = 565 + math.sin(x * 0.04) * 34 * envelope + math.sin(x * 0.109) * 14 * envelope
        points.append((x, y))
    wd.line(points, fill=(156, 221, 215, 225), width=4)
    for x, offset in [(108, -26), (248, 22), (410, -34), (540, 18)]:
        wd.ellipse((x - 4, 565 + offset - 4, x + 4, 565 + offset + 4), fill=(255, 246, 227, 230))
    base = composite(base, wave)
    base = composite(base, art)
    save_webp(add_grain(base, 1.8, 22), IMAGES / "field.webp")


def make_night_walk() -> None:
    width, height = 1000, 1200
    canvas = gradient(
        width,
        height,
        [(0, "#121435"), (0.36, "#39336f"), (0.61, "#9d5b7f"), (0.72, "#ee927e"), (0.77, "#6a3b69"), (0.86, "#1d1a45"), (1, "#090b21")],
    )
    add_radial_glow(canvas, 250, 310, 340, 310, (255, 204, 146), 0.38, 2.1)
    add_radial_glow(canvas, 720, 730, 580, 280, (255, 151, 119), 0.43, 1.7)
    base = Image.fromarray(np.clip(canvas, 0, 255).astype(np.uint8), "RGB")

    rng = random.Random(99)
    stars = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    sd = ImageDraw.Draw(stars)
    for _ in range(110):
        x = rng.randrange(10, width - 10)
        y = rng.randrange(15, 700)
        rr = rng.choice([0.7, 0.8, 1.0, 1.4, 1.8])
        sd.ellipse((x - rr, y - rr, x + rr, y + rr), fill=(255, 237, 194, rng.randrange(65, 200)))
    for x, y, s in [(92, 120, 6), (610, 110, 5), (844, 222, 4), (406, 190, 4)]:
        draw_sparkle(sd, x, y, s, (255, 238, 197, 205))
    base = composite(base, stars)

    # Moon.
    moon = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    md = ImageDraw.Draw(moon)
    md.ellipse((157, 215, 349, 407), fill=(255, 237, 194, 255))
    md.ellipse((222, 248, 272, 298), fill=(225, 193, 136, 80))
    md.ellipse((284, 334, 319, 369), fill=(225, 193, 136, 65))
    md.ellipse((195, 330, 216, 351), fill=(225, 193, 136, 65))
    base = composite(base, moon)

    skyline = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    d = ImageDraw.Draw(skyline)
    horizon_y = 860
    # Back row of buildings.
    x = -12
    while x < width + 20:
        w = rng.randrange(30, 68)
        h = rng.randrange(100, 285)
        top = horizon_y - h
        color = rng.choice(["#28214f", "#2d2456", "#332459"])
        d.rectangle((x, top, x + w, height), fill=color)
        if rng.random() < 0.35:
            d.rectangle((x + w // 2 - 1, top - rng.randrange(18, 58), x + w // 2 + 1, top), fill="#28214f")
        # A few lit windows.
        for wy in range(top + 18, min(top + h - 8, horizon_y - 6), 25):
            for wx in range(x + 9, x + w - 6, 18):
                if rng.random() < 0.16:
                    color_w = rng.choice([(255, 209, 148, 190), (255, 160, 130, 150), (248, 231, 189, 140)])
                    d.rectangle((wx, wy, wx + 5, wy + 7), fill=color_w)
        x += w + rng.randrange(-3, 8)
    # Darker front row with fewer lights.
    x = -20
    while x < width + 30:
        w = rng.randrange(48, 108)
        h = rng.randrange(90, 225)
        top = horizon_y + 38 - h
        color = rng.choice(["#11142f", "#0f122b", "#161533"])
        d.rectangle((x, top, x + w, height), fill=color)
        if rng.random() < 0.3:
            d.rectangle((x + w // 2 - 2, top - rng.randrange(15, 40), x + w // 2 + 2, top), fill="#11142f")
        for wy in range(top + 16, min(top + h - 5, height - 20), 28):
            for wx in range(x + 12, x + w - 9, 23):
                if rng.random() < 0.14:
                    color_w = rng.choice([(255, 196, 132, 190), (255, 154, 125, 160)])
                    d.rectangle((wx, wy, wx + 6, wy + 8), fill=color_w)
        x += w + rng.randrange(-5, 9)
    base = composite(base, skyline)

    foreground = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    fd = ImageDraw.Draw(foreground)
    fd.rectangle((0, 1092, width, height), fill=(7, 9, 28, 255))
    fd.rectangle((0, 1084, width, 1095), fill=(255, 145, 117, 185))
    for x in range(24, width, 78):
        fd.rectangle((x, 982, x + 5, 1090), fill=(11, 13, 36, 248))
    fd.rectangle((0, 976, width, 984), fill=(11, 13, 36, 248))
    fd.rectangle((0, 1120, width, 1200), fill=(12, 13, 39, 255))
    # Warm ripples of reflected light under the horizon.
    for i, (y, w, a) in enumerate([(1150, 210, 34), (1172, 150, 26), (1188, 90, 21)]):
        fd.rounded_rectangle((500 - w // 2, y, 500 + w // 2, y + 4), radius=2, fill=(255, 154, 123, a))
    base = composite(base, foreground)
    save_webp(add_grain(base, 2.0, 33), IMAGES / "night-walk.webp")


def make_avatar() -> None:
    width, height = 640, 640
    canvas = gradient(width, height, [(0, "#1c1e56"), (0.6, "#3e347b"), (1, "#251d52")])
    add_radial_glow(canvas, 445, 210, 300, 265, (255, 186, 123), 0.4, 2.0)
    add_radial_glow(canvas, 70, 590, 310, 250, (86, 124, 180), 0.24, 1.8)
    base = Image.fromarray(np.clip(canvas, 0, 255).astype(np.uint8), "RGB")

    rng = random.Random(2601)
    stars = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    sd = ImageDraw.Draw(stars)
    for _ in range(55):
        x = rng.randrange(8, width - 8)
        y = rng.randrange(8, 430)
        rr = rng.choice([0.7, 0.9, 1.2, 1.6])
        sd.ellipse((x - rr, y - rr, x + rr, y + rr), fill=(255, 238, 197, rng.randrange(80, 205)))
    draw_sparkle(sd, 92, 110, 8, (255, 238, 197, 220))
    draw_sparkle(sd, 540, 72, 5, (255, 238, 197, 205))
    base = composite(base, stars)

    moon = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    md = ImageDraw.Draw(moon)
    md.ellipse((325, 98, 571, 344), fill=(248, 231, 189, 255))
    md.ellipse((390, 138, 446, 194), fill=(220, 186, 127, 52))
    md.ellipse((484, 238, 526, 280), fill=(220, 186, 127, 50))
    md.ellipse((369, 250, 397, 278), fill=(220, 186, 127, 42))
    base = composite(base, moon)

    figure = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    fd = ImageDraw.Draw(figure)
    dark = (10, 12, 34, 255)
    darker = (7, 9, 26, 255)
    coral = (255, 145, 117, 255)
    cream = (255, 246, 227, 255)

    # Shoulders and jacket.
    fd.ellipse((74, 468, 578, 830), fill=dark)
    fd.polygon([(226, 475), (313, 560), (400, 475), (427, 620), (196, 620)], fill=dark)
    fd.line((254, 492, 313, 558, 374, 492), fill=(255, 145, 117, 150), width=5, joint="curve")
    fd.line((235, 555, 215, 636), fill=(156, 221, 215, 125), width=3)
    fd.line((392, 555, 416, 636), fill=(156, 221, 215, 125), width=3)

    # Neck and head silhouette.
    fd.rounded_rectangle((273, 392, 361, 514), radius=36, fill=dark)
    fd.ellipse((179, 194, 433, 470), fill=dark)
    fd.ellipse((280, 152, 358, 224), fill=dark)
    # A couple of hair strands to keep the silhouette soft.
    fd.ellipse((176, 330, 206, 440), fill=darker)
    fd.ellipse((399, 320, 432, 425), fill=darker)
    fd.arc((210, 215, 376, 425), start=214, end=292, fill=(43, 46, 102, 180), width=5)

    # Cushioned headphones: coral band and ear cups.
    fd.arc((154, 160, 456, 484), start=188, end=352, fill=coral, width=25)
    fd.arc((170, 176, 440, 468), start=192, end=348, fill=(248, 231, 189, 155), width=5)
    fd.rounded_rectangle((131, 295, 203, 430), radius=30, fill=coral)
    fd.rounded_rectangle((413, 295, 485, 430), radius=30, fill=coral)
    fd.rounded_rectangle((148, 314, 187, 411), radius=20, fill=darker)
    fd.rounded_rectangle((427, 314, 466, 411), radius=20, fill=darker)
    fd.rounded_rectangle((158, 325, 176, 402), radius=9, fill=(38, 39, 88, 255))
    fd.rounded_rectangle((437, 325, 455, 402), radius=9, fill=(38, 39, 88, 255))

    # Tiny cream shine marks.
    fd.ellipse((345, 240, 359, 247), fill=(58, 59, 115, 160))
    fd.ellipse((353, 274, 363, 281), fill=(58, 59, 115, 130))
    # Halo ring behind the head, partly visible at the edges.
    fd.arc((124, 124, 514, 520), start=146, end=214, fill=(248, 231, 189, 115), width=3)
    fd.arc((124, 124, 514, 520), start=36, end=71, fill=(248, 231, 189, 80), width=2)
    base = composite(base, figure)
    save_webp(add_grain(base, 1.8, 44), IMAGES / "avatar.webp")


NOTE_OFFSETS = {"C": 0, "C#": 1, "D": 2, "D#": 3, "E": 4, "F": 5, "F#": 6, "G": 7, "G#": 8, "A": 9, "A#": 10, "B": 11}


def note_freq(name: str) -> float:
    key = name[:-1]
    octave = int(name[-1])
    midi = 12 * (octave + 1) + NOTE_OFFSETS[key]
    return 440.0 * (2 ** ((midi - 69) / 12))


def envelope(length: int, sample_rate: int, attack: float, release: float) -> np.ndarray:
    t = np.arange(length) / sample_rate
    total = length / sample_rate
    rise = np.clip(t / max(attack, 1e-4), 0, 1)
    fall = np.clip((total - t) / max(release, 1e-4), 0, 1)
    return (np.sin(rise * np.pi / 2) ** 2) * (np.sin(fall * np.pi / 2) ** 2)


def make_bgm(ffmpeg: str) -> None:
    sample_rate = 44100
    duration = 38.0
    length = int(sample_rate * duration)
    left = np.zeros(length, dtype=np.float64)
    right = np.zeros(length, dtype=np.float64)
    rng = np.random.default_rng(20261221)

    chords = [
        (0.0, 10.5, ["A2", "E3", "B3", "C4", "E4"]),
        (9.0, 10.5, ["F2", "C3", "A3", "E4", "G4"]),
        (18.0, 10.5, ["C3", "G3", "E4", "B4", "D5"]),
        (27.0, 11.0, ["G2", "D3", "B3", "E4", "A4"]),
    ]
    for start, span, notes in chords:
        start_index = int(start * sample_rate)
        count = min(int(span * sample_rate), length - start_index)
        t = np.arange(count) / sample_rate
        env = envelope(count, sample_rate, 2.8, 3.2)
        for idx, name in enumerate(notes):
            freq = note_freq(name)
            amp = 0.07 if idx == 0 else (0.046 if idx == 1 else 0.034)
            wobble = 0.82 + 0.18 * np.sin(2 * np.pi * (0.11 + idx * 0.017) * t + idx)
            left_wave = np.sin(2 * np.pi * freq * 1.0012 * t) + 0.28 * np.sin(2 * np.pi * freq * 2 * t + 0.4) + 0.11 * np.sin(2 * np.pi * freq * 3 * t + idx)
            right_wave = np.sin(2 * np.pi * freq * 0.9988 * t + 0.2) + 0.28 * np.sin(2 * np.pi * freq * 2.002 * t + 0.7) + 0.11 * np.sin(2 * np.pi * freq * 3.001 * t + idx + 0.5)
            left[start_index : start_index + count] += left_wave * env * wobble * amp
            right[start_index : start_index + count] += right_wave * env * wobble * amp

    # Sparse glass-bell melody in A minor pentatonic.
    melody = ["A4", "C5", "E5", "D5", "G5", "E5", "C5", "A4", "E5", "G5", "A5", "E5", "D5", "C5", "G5", "E5", "D5", "A4", "C5", "E5", "G5", "E5", "D5", "A4", "C5", "D5", "E5", "G5", "E5", "C5", "A4", "E5"]
    step = 1.18
    for index, name in enumerate(melody):
        start = 1.35 + index * step
        if start > duration - 2.0:
            break
        if index % 7 in {4, 6}:
            continue
        freq = note_freq(name) * (2 if index % 4 == 3 else 1)
        count = min(int(3.2 * sample_rate), length - int(start * sample_rate))
        if count <= 0:
            continue
        t = np.arange(count) / sample_rate
        attack = np.clip(t / 0.018, 0, 1)
        env = attack * np.exp(-t / (0.58 + (index % 3) * 0.10))
        tone = np.sin(2 * np.pi * freq * t) + 0.33 * np.sin(2 * np.pi * freq * 2.004 * t) + 0.12 * np.sin(2 * np.pi * freq * 3.01 * t)
        strength = 0.10 - (index % 5) * 0.009
        pan = 0.5 + 0.32 * math.sin(index * 1.7)
        start_i = int(start * sample_rate)
        left[start_i : start_i + count] += tone * env * strength * (1 - pan)
        right[start_i : start_i + count] += tone * env * strength * pan

    # A barely-there bed of soft noise, like rain beyond a window.
    noise = rng.normal(0, 1, length)
    kernel = np.ones(38) / 38.0
    noise = np.convolve(noise, kernel, mode="same")
    fade = envelope(length, sample_rate, 3.5, 4.0)
    left += noise * fade * 0.018
    right += np.roll(noise, 37) * fade * 0.018

    master = envelope(length, sample_rate, 2.4, 4.2)
    stereo = np.stack([left * master, right * master], axis=1)
    peak = float(np.max(np.abs(stereo)))
    if peak > 0:
        stereo = stereo * (0.71 / peak)
    pcm = np.int16(np.clip(stereo, -1, 1) * 32767)
    AUDIO.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp_dir:
        wav_path = Path(tmp_dir) / "bgm.wav"
        with wave.open(str(wav_path), "wb") as handle:
            handle.setnchannels(2)
            handle.setsampwidth(2)
            handle.setframerate(sample_rate)
            handle.writeframes(pcm.tobytes())
        out_path = AUDIO / "bgm.mp3"
        subprocess.run(
            [
                ffmpeg,
                "-y",
                "-loglevel",
                "error",
                "-i",
                str(wav_path),
                "-codec:a",
                "libmp3lame",
                "-b:a",
                "72k",
                "-ar",
                str(sample_rate),
                "-ac",
                "2",
                "-metadata",
                "title=凌晨一点的留声机（演示样本）",
                "-metadata",
                "artist=亮相原创演示",
                str(out_path),
            ],
            check=True,
        )
    if out_path.stat().st_size > 2 * 1024 * 1024:
        raise RuntimeError("演示 BGM 超过 2 MB")
    with out_path.open("rb") as handle:
        head = handle.read(4)
    if not (head.startswith(b"ID3") or head[0] == 0xFF):
        raise RuntimeError("FFmpeg 没有生成有效的 MP3 文件")


def build_zip(source_dir: Path, destination: Path, extra: dict[str, bytes] | None = None) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    files = sorted(path for path in source_dir.rglob("*") if path.is_file())
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in files:
            info = zipfile.ZipInfo(path.relative_to(source_dir).as_posix(), date_time=(2026, 12, 21, 12, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o100644 & 0xFFFF) << 16
            archive.writestr(info, path.read_bytes())
        for name, content in (extra or {}).items():
            info = zipfile.ZipInfo(name, date_time=(2026, 12, 21, 12, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o100644 & 0xFFFF) << 16
            archive.writestr(info, content)


def make_invalid_sample() -> None:
    html = """<!doctype html>
<html lang="zh-CN"><head><title>""" + "超长标题" * 42 + """</title>
<link rel="stylesheet" href="https://fonts.example.com/not-local.css">
</head><body>
<form><input name="name"></form>
<iframe src="https://example.com/embed"></iframe>
<a href="https://example.com" target="_blank">外链</a>
<img src="data:image/png;base64,AAAA" alt="">
<script src="assets/js/app.js"></script>
</body></html>"""
    css = '@import url("https://cdn.example.com/reset.css");\nbody{background:url("https://example.com/bg.png")}\n'
    js = "const response = fetch('/api/data');\nlocalStorage.setItem('draft', response);\nwindow.open('https://example.com');\n"
    extra = {
        "index.html": html.encode("utf-8"),
        "assets/css/style.css": css.encode("utf-8"),
        "assets/js/app.js": js.encode("utf-8"),
        "assets/images/too-big.png": b"0" * (420 * 1024),
    }
    target = SAMPLES / "invalid-for-audit-demo.zip"
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name, content in extra.items():
            info = zipfile.ZipInfo(name, date_time=(2026, 12, 21, 12, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o100644 & 0xFFFF) << 16
            archive.writestr(info, content)

    # Technically unpublishable: there is no root index html. A missing entry is one of
    # the hard failures mirrored from the formal validator.
    blocked = SAMPLES / "missing-index-demo.zip"
    with zipfile.ZipFile(blocked, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name, content in {
            "assets/css/style.css": b"body{color:#17143a}",
            "assets/images/preview.webp": b"RIFF0000WEBP",
            "assets/audio/bgm.mp3": b"ID3" + b"\x00" * 96,
        }.items():
            info = zipfile.ZipInfo(name, date_time=(2026, 12, 22, 12, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o100644 & 0xFFFF) << 16
            archive.writestr(info, content)

    # Fully acceptable to the formal upload validator, but intentionally exceeds quality
    # suggestions (image size, total package size, autoplay). These only produce warnings.
    warnings_only = SAMPLES / "warnings-only-demo.zip"
    warning_html = b"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>\xe6\x8f\x90\xe9\x86\x92\xe6\xa0\xb7\xe6\x9c\xac \xc2\xb7 \xe6\x98\x9f\xe5\xa4\x9c\xe6\x85\xa2\xe8\xb0\x83</title>
<link rel="stylesheet" href="assets/css/site.css">
</head><body><main><h1>\xe6\x98\x9f\xe5\xa4\x9c\xe6\x85\xa2\xe8\xb0\x83</h1><p>\xe5\x8f\xaf\xe4\xbb\xa5\xe6\xad\xa3\xe5\xb8\xb8\xe9\xa2\x84\xe8\xa7\x88\xe7\x9a\x84\xe4\xbd\x93\xe9\xaa\x8c\xe6\xa0\xb7\xe6\x9c\xac\xe3\x80\x82</p></main>
<audio src="assets/audio/bgm.mp3" preload="auto" autoplay></audio>
<img src="assets/images/cover.jpg" alt="">
<script src="assets/js/main.js"></script></body></html>"""
    warning_files = {
        "index.html": warning_html,
        "assets/css/site.css": b"body{color:#26204a;font-family:serif}",
        "assets/js/main.js": b"document.body.dataset.ready='true';",
        "assets/images/cover.jpg": b"\xff\xd8\xff" + b"0" * (500 * 1024),
        "assets/images/scene-a.png": b"0" * (3 * 1024 * 1024),
        "assets/images/scene-b.png": b"0" * (3 * 1024 * 1024),
        "assets/audio/bgm.mp3": b"ID3" + b"\x00" * 256,
    }
    with zipfile.ZipFile(warnings_only, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name, content in warning_files.items():
            info = zipfile.ZipInfo(name, date_time=(2026, 12, 22, 12, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o100644 & 0xFFFF) << 16
            archive.writestr(info, content)


def main() -> int:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        print("未找到 ffmpeg，无法编码演示 BGM。", file=sys.stderr)
        return 2
    for directory in (IMAGES, AUDIO, SAMPLES):
        directory.mkdir(parents=True, exist_ok=True)
    print("绘制原创图片…")
    make_cover()
    make_field()
    make_night_walk()
    make_avatar()
    print("合成原创 BGM…")
    make_bgm(ffmpeg)
    valid_zip = SAMPLES / "xingye-showcase.zip"
    build_zip(SRC, valid_zip)
    make_invalid_sample()
    print("样本已生成：")
    for path in sorted([valid_zip, SAMPLES / "invalid-for-audit-demo.zip", SAMPLES / "missing-index-demo.zip", SAMPLES / "warnings-only-demo.zip"]):
        print(f"  {path.name}: {path.stat().st_size / 1024:.1f} KB")
    print("站点素材：")
    for path in sorted(IMAGES.glob("*")) + [AUDIO / "bgm.mp3"]:
        print(f"  {path.relative_to(SRC).as_posix()}: {path.stat().st_size / 1024:.1f} KB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
