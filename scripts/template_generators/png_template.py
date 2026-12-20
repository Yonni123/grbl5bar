import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw
from PIL.PngImagePlugin import PngInfo

PROJECT_ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
from scripts.config.config import CONFIG


DEFAULT_DPI = 300
MM_PER_INCH = 25.4

# Fully transparent background so the template works as an overlay.
BACKGROUND = (0, 0, 0, 0)
# #ff0000 at 65% opacity.
BOUNDARY = (255, 0, 0, round(0.65 * 255))


def mm_to_px(mm, dpi):
    return round(mm * dpi / MM_PER_INCH)


def add_rect(draw, x, y, w, h, dpi):
    # Convert both edges (not the width) so adjacent rectangles
    # never get 1 px gaps or overlaps from rounding.
    x0, y0 = mm_to_px(x, dpi), mm_to_px(y, dpi)
    x1, y1 = mm_to_px(x + w, dpi), mm_to_px(y + h, dpi)

    if x1 > x0 and y1 > y0:
        # Pillow includes the end pixel, hence the -1.
        draw.rectangle((x0, y0, x1 - 1, y1 - 1), fill=BOUNDARY)


def generate_png(output_path, dpi=DEFAULT_DPI):
    ws = CONFIG["workspace"]

    width = float(ws["paper_width"])
    height = float(ws["paper_height"])
    border = float(ws["border_margin"])
    corner = float(ws["corner_margin"])

    if width <= 0 or height <= 0:
        raise ValueError("Invalid paper dimensions.")

    if border < 0 or corner < 0:
        raise ValueError("Margins cannot be negative.")

    if 2 * border >= min(width, height):
        raise ValueError("Border margin is too large.")

    if 2 * corner > min(width, height):
        raise ValueError("Corner margin is too large.")

    if corner < border:
        raise ValueError("Corner margin must be at least as large as border margin.")

    if dpi <= 0:
        raise ValueError("DPI must be positive.")

    pixels = (mm_to_px(width, dpi), mm_to_px(height, dpi))
    image = Image.new("RGBA", pixels, BACKGROUND)
    # Rectangles never overlap, so drawing replaces pixels directly
    # and each keeps exactly the BOUNDARY alpha.
    draw = ImageDraw.Draw(image)

    # Border strips.
    add_rect(draw, 0, 0, width, border, dpi)
    add_rect(draw, 0, height - border, width, border, dpi)
    add_rect(draw, 0, border, border, height - 2 * border, dpi)
    add_rect(draw, width - border, border, border, height - 2 * border, dpi)

    # Corner squares, immediately inside the border.
    size = corner - border
    if size > 0:
        add_rect(draw, border, border, size, size, dpi)
        add_rect(draw, width - corner, border, size, size, dpi)
        add_rect(draw, border, height - corner, size, size, dpi)
        add_rect(draw, width - corner, height - corner, size, size, dpi)

    # Embedded workspace configuration (stored as a PNG text chunk).
    workspace = {
        "version": 1,
        "width": width,
        "height": height,
        "border": border,
        "corner": corner,
        "units": "mm",
    }
    metadata = PngInfo()
    metadata.add_text("workspace", json.dumps(workspace))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(
        output_path,
        format="PNG",
        dpi=(dpi, dpi),          # Gives the image its physical size.
        pnginfo=metadata,
        optimize=True,
    )

    print(f"Generated: {output_path}")
    print(f"Document: {width} x {height} mm")
    print(f"Image: {pixels[0]} x {pixels[1]} px at {dpi} DPI")


def main():
    script_dir = Path(__file__).resolve().parent
    output = (
        Path(sys.argv[1]).resolve()
        if len(sys.argv) > 1
        else script_dir / "TEMPLATE.png"
    )

    try:
        dpi = int(sys.argv[2]) if len(sys.argv) > 2 else DEFAULT_DPI
        generate_png(output, dpi)
    except (OSError, KeyError, TypeError, ValueError) as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
