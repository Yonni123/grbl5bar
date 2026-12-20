"""Generate an empty DrawingBotV3 project with safe margins from the workspace config.

Usage: python generate_drawbot.py [OUTPUT.drawingbotv3]

Without an argument, TEMPLATE.drawingbotv3 is written next to this script.
The padding is chosen so that the usable rectangle never touches the border
strips or the corner squares. No guide shapes are added to the drawing.
"""
import json
import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
from scripts.config.config import CONFIG


# Window layout, copied from a project saved by DrawingBotV3.
PANES = [
    ('titledPaneDrawingArea', 0),
    ('titledPaneImageProcessing', 1),
    ('titledPanePathFindingControls', 2),
    ('titledPanePenSettings', 3),
    ('titledPaneVersionControl', 5),
    ('titledPaneBatchProcessing', 4),
]
COLUMNS = [
    'columnEnableImageFilter',
    'columnImageFilterType',
    'columnImageFilterSettings',
    'drawingSetNameColumn',
    'drawingSetPensColumn',
    'drawingSetDistributionTypeColumn',
    'drawingSetDistributionOrderColumn',
    'drawingSetColourSeperatorColumn',
    'drawingSetPercentageColumn',
    'penEnableColumn',
    'penTypeColumn',
    'penNameColumn',
    'penColourColumn',
    'penStrokeColumn',
    'penPercentageColumn',
    'penWeightColumn',
    'penLinesColumn',
    'versionThumbColumn',
    'versionNameColumn',
    'versionRatingColumn',
    'versionDateColumn',
    'versionNotesColumn',
    'versionPFMColumn',
    'versionFileColumn',
    'tableColumnFileFormat',
    'tableColumnPerDrawing',
    'tableColumnPerPen',
    'tableColumnPerGroup',
]
HIDDEN_COLUMNS = [
    'drawingSetPercentageColumn',
    'penWeightColumn',
    'versionNotesColumn',
    'versionPFMColumn',
    'versionFileColumn',
]


def ui_nodes():
    panes = [
        {"id": name, "properties": {
            "Node:position": {"childIndex": index, "parentID": "vBoxSettingsLeft"},
            "TitledPane:expanded": True,
        }}
        for name, index in PANES
    ]
    columns = [
        {"id": name, "properties": {"TableColumnBase:visible": name not in HIDDEN_COLUMNS}}
        for name in COLUMNS
    ]
    table = {"id": "tableViewImageFilters", "properties": {}}
    return panes + [table] + columns


def new_project():
    """An empty project: no image, one black pen, Sketch Lines PFM."""
    settings = {'image_settings': {'imageRotation': 'R0',
                                   'imageFlipHorizontal': False,
                                   'imageFlipVertical': False,
                                   'cropStartX': 0.0,
                                   'cropStartY': 0.0,
                                   'cropEndX': 0.0,
                                   'cropEndY': 0.0},
                'image_filters': {'presetType': 'image_filters',
                                  'version': '2.0',
                                  'presetSubType': 'User',
                                  'presetName': 'New Preset',
                                  'enabled': True,
                                  'userCreated': True,
                                  'data': {'filters': []}},
                'ui_settings': {'presetType': 'ui_settings',
                                'version': '2.0',
                                'presetSubType': 'User',
                                'presetName': 'New Preset',
                                'enabled': True,
                                'userCreated': True,
                                'data': {'settings': {'backgroundColor': '-13421773',
                                                      'blendMode': 'Normal',
                                                      'canvasColor': '-1'}}},
                'versions': {},
                'ui_state': {'nodes': ui_nodes()},
                'drawing_area': {'presetType': 'drawing_area',
                                 'version': '2.0',
                                 'presetSubType': 'User',
                                 'presetName': 'New Preset',
                                 'enabled': True,
                                 'userCreated': True,
                                 'data': {'settings': {'drawingAreaPaddingLeft': '1.0',
                                                       'drawingAreaPaddingBottom': '1.0',
                                                       'inputUnits': 'mm',
                                                       'drawingAreaGang': 'true',
                                                       'drawingAreaHeight': '148.0',
                                                       'drawingAreaPaddingRight': '1.0',
                                                       'rescaleMode': 'High Quality',
                                                       'drawingAreaPaddingTop': '1.0',
                                                       'useOriginalSizing': 'false',
                                                       'drawingAreaWidth': '210.0',
                                                       'scalingMode': 'Crop to fit',
                                                       'targetPenWidth': '0.3'}}},
                'drawing_sets': {'drawingSets': [{'type': 'Copic',
                                                  'name': 'Dark Greys',
                                                  'pens': [{'source': {'type': 'Copic Original',
                                                                       'name': '100 Black',
                                                                       'argb': -13554901,
                                                                       'distributionWeight': 100,
                                                                       'strokeSize': 1.0,
                                                                       'isEnabled': True},
                                                            'penNumber': '0',
                                                            'isEnabled': 'true',
                                                            'type': 'Copic Original',
                                                            'name': '100 Black',
                                                            'argb': '-16777216',
                                                            'distributionWeight': '100',
                                                            'strokeSize': '0.4',
                                                            'colorSplitMultiplier': '1.0',
                                                            'colorSplitOpacity': '0.25',
                                                            'colorSplitOffsetX': '0.0',
                                                            'colorSplitOffsetY': '0.0'}],
                                                  'distributionOrder': 'Darkest first (Default)',
                                                  'distributionType': 'Even weighted',
                                                  'colorHandler': 'Default'}],
                                 'activeSet': 0},
                'optional_data': {'exportDirectory': '', 'importDirectory': ''},
                'pfm_settings': {'pfmFactory': 'Sketch Lines PFM',
                                 'selectedPreset': 'Sketch Lines PFM:Micro Detail',
                                 'pfmSettings': {'Plotting Resolution': '1.0',
                                                 'Shading Delta Angle': '180.0',
                                                 'Erase Radius Min': '1.0',
                                                 'Shading Threshold': '50.0',
                                                 'Start Angle Min': '-360',
                                                 'Erase Min': '50',
                                                 'Shading': 'false',
                                                 'Squiggle Max Length': '5000',
                                                 'Erase Radius Max': '1.0',
                                                 'Should Lift Pen': 'true',
                                                 'Line Max Length': '10',
                                                 'Line Max Limit': '-1',
                                                 'Angle Tests': '20',
                                                 'Drawing Delta Angle': '360.0',
                                                 'Tone': '50.0',
                                                 'Start Angle Max': '360',
                                                 'Line Min Length': '2',
                                                 'Erase Max': '125',
                                                 'Squiggle Min Length': '50',
                                                 'Random Seed': '0',
                                                 'Unlimited Tests': 'true',
                                                 'Line Density': '75.0',
                                                 'Squiggle Max Deviation': '0.0'}}}
    now = datetime.now()
    hour = now.hour % 12 or 12
    stamp = f"{now.month}/{now.day}/{now:%y}, {hour}:{now:%M:%S %p}"
    return {
        **{'presetType': 'project', 'version': '2.0.0', 'presetSubType': 'User', 'presetName': 'New Preset', 'enabled': True, 'userCreated': True},
        "data": {**{'name': '', 'imagePath': '', 'notes': '', 'thumbnailID': '', 'rating': 0.0}, "timeStamp": stamp, "settings": settings},
    }


def safe_padding(width, height, border, corner):
    """Return (left/right, top/bottom) padding for the largest safe rectangle.

    Corners are avoided by insetting one pair of sides by the corner margin.
    Doing that on the sides along the longer dimension keeps the most area.
    """
    if width >= height:
        return corner, border
    return border, corner


def main():
    output = (
        Path(sys.argv[1]).resolve()
        if len(sys.argv) > 1
        else Path(__file__).resolve().parent / "TEMPLATE.drawingbotv3"
    )

    try:
        ws = CONFIG["workspace"]
        width = float(ws["paper_width"])
        height = float(ws["paper_height"])
        border = float(ws["border_margin"])
        corner = float(ws["corner_margin"])

        if width <= 0 or height <= 0:
            raise ValueError("Invalid paper dimensions.")
        if border < 0 or corner < border:
            raise ValueError("Need 0 <= border margin <= corner margin.")

        pad_x, pad_y = safe_padding(width, height, border, corner)
        if 2 * pad_x >= width or 2 * pad_y >= height:
            raise ValueError("Margins leave no drawing area.")

        project = new_project()
        area = project["data"]["settings"]["drawing_area"]["data"]["settings"]

        # DrawingBotV3 stores these values as strings.
        area.update({
            "inputUnits": "mm",
            "useOriginalSizing": "false",
            "drawingAreaGang": "false",
            "drawingAreaWidth": str(width),
            "drawingAreaHeight": str(height),
            "drawingAreaPaddingLeft": str(pad_x),
            "drawingAreaPaddingRight": str(pad_x),
            "drawingAreaPaddingTop": str(pad_y),
            "drawingAreaPaddingBottom": str(pad_y),
        })

        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(project, indent=2), encoding="utf-8")
    except (OSError, KeyError, TypeError, ValueError) as e:
        sys.exit(f"Error: {e}")

    print(f"Generated: {output}")
    print(f"Page: {width} x {height} mm")
    print(f"Padding: left/right {pad_x}, top/bottom {pad_y} mm")
    print(f"Drawing area: {width - 2 * pad_x} x {height - 2 * pad_y} mm")


if __name__ == "__main__":
    main()