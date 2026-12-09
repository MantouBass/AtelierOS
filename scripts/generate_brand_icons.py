"""Render the AtelierOS mark and export the desktop icon assets with Pillow."""

import hashlib
from io import BytesIO
import json
import math
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw


ROOT = Path(__file__).resolve().parents[1]
WINDOWS = Path("resources/windows")
TAURI = Path("src-tauri/icons")
CANVAS_SIZE = (1024, 1024)
PNG_SIZE = (512, 512)
ICO_SIZES = [(edge, edge) for edge in (16, 24, 32, 48, 64, 128, 256)]

SLATE = "#0F111A"
OBSIDIAN = "#181C30"
VIOLET = "#7C5CFF"
CYAN = "#38BDF8"
WHITE = "#F8FAFC"


def squircle_mask(inset: int = 0) -> Image.Image:
    center = (CANVAS_SIZE[0] - 1) / 2
    radius = 480
    exponent = 4.25
    points = []
    for step in range(720):
        angle = math.tau * step / 720
        x, y = math.cos(angle), math.sin(angle)
        scale = (abs(x) ** exponent + abs(y) ** exponent) ** (-1 / exponent)
        x, y = x * scale, y * scale

        # Offset along the surface normal to keep the border 18 px wide.
        normal_x = math.copysign(abs(x) ** (exponent - 1), x)
        normal_y = math.copysign(abs(y) ** (exponent - 1), y)
        normal_length = math.hypot(normal_x, normal_y)
        points.append((
            round(center + radius * x - inset * normal_x / normal_length),
            round(center + radius * y - inset * normal_y / normal_length),
        ))

    mask = Image.new("L", CANVAS_SIZE)
    ImageDraw.Draw(mask).polygon(points, fill=255)
    return mask


def render_icon() -> Image.Image:
    vertical_ramp = Image.linear_gradient("L").resize(CANVAS_SIZE)
    horizontal_ramp = vertical_ramp.transpose(Image.Transpose.ROTATE_90)
    diagonal_ramp = ImageChops.add(horizontal_ramp, vertical_ramp, scale=2)
    canvas = Image.composite(
        Image.new("RGBA", CANVAS_SIZE, OBSIDIAN),
        Image.new("RGBA", CANVAS_SIZE, SLATE),
        diagonal_ramp,
    )

    outer = squircle_mask()
    ring = ImageChops.subtract(outer, squircle_mask(inset=18))
    canvas.paste(VIOLET, (0, 0), ring.point(lambda value: round(value * 0.45)))

    # The bar extends under both legs so the white silhouette sets its ends.
    bar = Image.new("L", CANVAS_SIZE)
    ImageDraw.Draw(bar).polygon(
        [(399, 610), (616, 584), (648, 695), (376, 695)], fill=255
    )
    accent_ramp = horizontal_ramp.point(
        lambda value: max(0, min(255, round((value - 98) * 255 / (157 - 98))))
    )
    accent = Image.composite(
        Image.new("RGBA", CANVAS_SIZE, CYAN),
        Image.new("RGBA", CANVAS_SIZE, VIOLET),
        accent_ramp,
    )
    canvas.paste(accent, (0, 0), bar)
    ImageDraw.Draw(canvas).polygon(
        [(444, 213), (580, 213), (815, 786), (663, 786),
         (512, 404), (361, 786), (209, 786)],
        fill=WHITE,
    )
    canvas.putalpha(outer)
    return canvas


def encode(image: Image.Image, image_format: str, **options) -> bytes:
    with BytesIO() as buffer:
        image.save(buffer, format=image_format, **options)
        return buffer.getvalue()


def main() -> None:
    canvas = render_icon()
    frames = {
        size: canvas.resize(size, Image.Resampling.LANCZOS)
        for size in [*ICO_SIZES, PNG_SIZE]
    }
    png = encode(frames[PNG_SIZE], "PNG")
    ico = encode(
        frames[ICO_SIZES[-1]],
        "ICO",
        sizes=ICO_SIZES,
        append_images=[frames[size] for size in ICO_SIZES[:-1]],
    )

    files = {
        WINDOWS / "app-icon.png": png,
        Path("AtelierOS.png"): png,
        WINDOWS / "app-icon.ico": ico,
        Path("icon.ico"): ico,
        TAURI / "icon.ico": ico,
        TAURI / "32x32.png": encode(frames[(32, 32)], "PNG"),
        TAURI / "128x128.png": encode(frames[(128, 128)], "PNG"),
        TAURI / "128x128@2x.png": encode(frames[(256, 256)], "PNG"),
        TAURI / "icon.png": png,
    }
    manifest = {
        "source": "scripts/generate_brand_icons.py",
        "canvas_size": CANVAS_SIZE,
        "png_size": PNG_SIZE,
        "ico_sizes": ICO_SIZES,
        "files": {
            name: hashlib.sha256(files[WINDOWS / name]).hexdigest()
            for name in ("app-icon.png", "app-icon.ico")
        },
    }
    files[WINDOWS / "manifest.json"] = (json.dumps(manifest, indent=2) + "\n").encode("utf-8")

    for path, data in files.items():
        (ROOT / path).write_bytes(data)


if __name__ == "__main__":
    main()
