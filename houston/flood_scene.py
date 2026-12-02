"""Convert an ArcGIS Pro flood export to a water surface in viewer coordinates."""

import json
import math
import re
import threading

MAX_UPLOAD = 64 * 1024 * 1024
FRAME_SLOT = threading.BoundedSemaphore(1)
ROUTE = re.compile(r'/api/jobs/([0-9a-f]{32})/(simulation-aoi|simulation-frame)')


def handle_request(handler, endpoint, jobs, method):
    match = ROUTE.fullmatch(endpoint)
    if not match:
        return False
    job_id, action = match.groups()
    if method != ('GET' if action == 'simulation-aoi' else 'POST'):
        handler.json_response({'error': 'Method is unavailable'}, 405)
        return True
    folder = jobs / job_id
    try:
        aoi = json.loads((folder / 'aoi.geojson').read_text())
        manifest = json.loads((folder / 'web/data/manifest.json').read_text())
        if action == 'simulation-aoi':
            features = aoi if aoi['type'] == 'FeatureCollection' else {
                'type': 'FeatureCollection',
                'features': [aoi if aoi['type'] == 'Feature' else
                             {'type': 'Feature', 'geometry': aoi, 'properties': {}}],
            }
            handler.json_response(features)
            return True

        expected = {f'http://{host}:{handler.server.server_port}' for host in ('localhost', '127.0.0.1')}
        if handler.headers.get('Origin') not in expected:
            handler.json_response({'error': 'Open the viewer from localhost to import files'}, 403)
            return True
        if handler.headers.get('Content-Type') != 'application/octet-stream':
            handler.json_response({'error': 'Expected paired TIFF bytes'}, 415)
            return True
        length = int(handler.headers.get('Content-Length', '0'))
        depth_length = int(handler.headers.get('X-Depth-Bytes', '0'))
        if not 0 < depth_length < length <= MAX_UPLOAD:
            raise ValueError('Select a TIFF pair totaling at most 64 MiB per time step.')
        if not FRAME_SLOT.acquire(blocking=False):
            handler.json_response({'error': 'A water frame is being prepared. Try again shortly.'}, 409)
            return True
        try:
            depth, height = handler.rfile.read(depth_length), handler.rfile.read(length - depth_length)
            if len(depth) + len(height) != length:
                raise ValueError('The TIFF upload ended early.')
            handler.json_response(make_frame(depth, height, manifest, aoi))
        finally:
            FRAME_SLOT.release()
    except FileNotFoundError:
        handler.json_response({'error': 'Process this area to completion before importing a simulation.'}, 404)
    except (ValueError, TypeError, KeyError, RuntimeError, OSError) as exc:
        handler.json_response({'error': str(exc)}, 400)
    return True


def make_frame(depth_tiff, height_tiff, manifest, aoi):
    import numpy as np
    from pyproj import Transformer
    from rasterio.crs import CRS
    from rasterio.io import MemoryFile
    from rasterio.transform import from_origin
    from rasterio.warp import Resampling, reproject
    from shapely import box, covers, union_all
    from shapely.geometry import shape
    from shapely.ops import transform

    crs = CRS.from_wkt(manifest['projection_wkt'])
    features = aoi['features'] if aoi['type'] == 'FeatureCollection' else [aoi]
    geometry = union_all([shape(f['geometry'] if f['type'] == 'Feature' else f) for f in features])
    projected = transform(Transformer.from_crs(4326, crs, always_xy=True).transform, geometry)
    west, south, east, north = projected.bounds
    if not (east > west and north > south):
        raise ValueError('The selected area has no usable extent.')

    def read_grid(dataset, shape_, grid, label):
        if dataset.driver != 'GTiff' or dataset.count != 1 or not dataset.crs:
            raise ValueError(f'{label} must be a georeferenced single-band GeoTIFF.')
        if dataset.width * dataset.height > 20_000_000:
            raise ValueError(f'{label} exceeds 20 million source cells.')
        source = dataset.read(1, masked=True).astype('float32').filled(np.nan)
        output = np.full(shape_, np.nan, dtype='float32')
        reproject(source, output, src_transform=dataset.transform, src_crs=dataset.crs,
                  src_nodata=np.nan, dst_transform=grid, dst_crs=crs, dst_nodata=np.nan,
                  resampling=Resampling.nearest)
        return output

    for raw in (depth_tiff, height_tiff):
        if raw[:4] not in (b'II*\x00', b'MM\x00*', b'II+\x00', b'MM\x00+'):
            raise ValueError('Select GeoTIFFs exported by ArcGIS Pro.')
    with MemoryFile(depth_tiff) as depth_file, MemoryFile(height_tiff) as height_file:
        with depth_file.open() as depth_src, height_file.open() as height_src:
            if (depth_src.crs, depth_src.transform, depth_src.shape) != (
                height_src.crs, height_src.transform, height_src.shape
            ):
                raise ValueError('Export depth and absolute height together on the same grid.')
            cell = max(east - west, north - south) / 256
            width, rows = max(1, math.ceil((east - west) / cell)), max(1, math.ceil((north - south) / cell))
            dx, dy = (east - west) / width, (north - south) / rows
            grid = from_origin(west, north, dx, dy)
            depth = read_grid(depth_src, (rows, width), grid, 'Water Depth')
            height = read_grid(height_src, (rows, width), grid, 'Water Absolute Height')

    r, c = np.where(np.isfinite(depth) & np.isfinite(height))
    x, y = west + c * dx, north - r * dy
    inside = covers(projected, box(x, y - dy, x + dx, y))
    if not np.any(inside):
        raise ValueError('The export pair has no valid cells within the completed area.')
    wet = inside & (depth[r, c] > 0)
    r, c, x, y = r[wet], c[wet], x[wet], y[wet]
    water = np.column_stack((x, y, height[r, c] - float(manifest['elevation_origin_m']), depth[r, c]))
    return {'cellWidth': dx, 'cellHeight': dy, 'cells': water.round(4).ravel().tolist()}
