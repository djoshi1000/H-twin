"""Convert a simple ArcGIS Pro layer symbol into a Houston style preset."""

import argparse
import json
from pathlib import Path
import re


def convert(layer, target):
    if not re.fullmatch(r'[a-z][a-z0-9_-]{0,79}', target):
        raise ValueError('Use a viewer layer ID such as buildings or ctx_metro_stops.')
    symbology = layer.symbology
    renderer = getattr(symbology, 'renderer', None)
    if renderer is None or renderer.type != 'SimpleRenderer':
        raise ValueError('Choose a feature layer with Single Symbol rendering.')
    color = renderer.symbol.color
    if 'RGB' not in color:
        raise ValueError('Set the symbol color to RGB in ArcGIS Pro before exporting.')
    red, green, blue, alpha = color['RGB']
    transparency = layer.transparency if layer.supports('TRANSPARENCY') else 0
    style = {
        'color': '#{:02x}{:02x}{:02x}'.format(round(red), round(green), round(blue)),
        'opacity': (alpha / 100) * (1 - transparency / 100),
    }
    return {'version': 1, 'layers': {target: style}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('layer_file', type=Path)
    parser.add_argument('target_layer')
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    import arcpy

    layer_file = arcpy.mp.LayerFile(str(args.layer_file.resolve()))
    layers = [layer for layer in layer_file.listLayers() if layer.isFeatureLayer]
    if len(layers) != 1:
        parser.error('Save one ArcGIS Pro feature layer per .lyrx file.')
    try:
        result = convert(layers[0], args.target_layer)
    except ValueError as error:
        parser.error(str(error))
    args.output.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
