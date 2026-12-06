import sys
from pathlib import Path
import xml.etree.ElementTree as ET

PROJECT_ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
from scripts.config.config import CONFIG


SVG_NS = "http://www.w3.org/2000/svg"
INKSCAPE_NS = "http://www.inkscape.org/namespaces/inkscape"
FIVEBAR_NS = "https://fivebar-plotter.local/ns/workspace"

ET.register_namespace("", SVG_NS)
ET.register_namespace("inkscape", INKSCAPE_NS)
ET.register_namespace("fivebar", FIVEBAR_NS)


def tag(ns, name):
    return f"{{{ns}}}{name}"


def add_layer(parent, name, layer_id):
    return ET.SubElement(parent, tag(SVG_NS, "g"), {
        "id": layer_id,
        tag(INKSCAPE_NS, "groupmode"): "layer",
        tag(INKSCAPE_NS, "label"): name,
    })


def add_rect(parent, x, y, w, h):
    ET.SubElement(parent, tag(SVG_NS, "rect"), {
        "x": str(x), "y": str(y),
        "width": str(w), "height": str(h),
        "fill": "#ff0000",
        "fill-opacity": "0.65",
        "stroke": "none",
    })


def generate_svg(output_path):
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

    root = ET.Element(tag(SVG_NS, "svg"), {
        "width": f"{width}mm",
        "height": f"{height}mm",
        "viewBox": f"0 0 {width} {height}",
        "version": "1.1",
    })

    # Embedded workspace configuration.
    metadata = ET.SubElement(root, tag(SVG_NS, "metadata"))
    ET.SubElement(metadata, tag(FIVEBAR_NS, "workspace"), {
        "version": "1",
        "width": str(width),
        "height": str(height),
        "border": str(border),
        "corner": str(corner),
        "units": "mm",
    })

    # Bottom layer, Artwork layer.
    add_layer(root, "Artwork", "artwork")

    # Top layer, Boundaries layer.
    boundaries = add_layer(root, "Robot Boundaries", "boundaries")

    # Border strips.
    add_rect(boundaries, 0, 0, width, border)
    add_rect(boundaries, 0, height - border, width, border)
    add_rect(boundaries, 0, border, border, height - 2 * border)
    add_rect(boundaries, width - border, border, border, height - 2 * border)

    # Corner squares, immediately inside the border.
    size = corner - border
    if size > 0:
        add_rect(boundaries, border, border, size, size)
        add_rect(boundaries, width - corner, border, size, size)
        add_rect(boundaries, border, height - corner, size, size)
        add_rect(boundaries, width - corner, height - corner, size, size)

    tree = ET.ElementTree(root)
    ET.indent(tree, space="  ")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    tree.write(output_path, encoding="utf-8", xml_declaration=True)

    print(f"Generated: {output_path}")
    print(f"Document: {width} x {height} mm")


def main():
    script_dir = Path(__file__).resolve().parent
    output = (
        Path(sys.argv[1]).resolve()
        if len(sys.argv) > 1
        else script_dir / "TEMPLATE.svg"
    )

    try:
        generate_svg(output)
    except (OSError, KeyError, TypeError, ValueError) as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
