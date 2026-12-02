"""Reuse verified LiDAR intermediates while rebuilding the other scene layers."""

import json
from pathlib import Path
import shutil

RASTER_REPORT = 'rasters/lidar_report.json'
PRODUCTS = ('crop_30m.laz', 'report.json', 'rasters/dtm.tif',
            'rasters/dsm.tif', 'rasters/surface_height.tif', RASTER_REPORT)
CHECKPOINT = 'lidar_checkpoint.json'
CROP_SETTINGS = ('source_crs', 'vertical_unit', 'resolution')


def stamp(path):
    stat = path.stat()
    if not stat.st_size:
        raise ValueError(f'Empty LiDAR input or output: {path}')
    return [stat.st_size, stat.st_mtime_ns]


def key(geom, metric, sources, settings):
    return {
        'version': 1,
        'area': geom.wkb_hex,
        'crs': metric.to_wkt(),
        'settings': [settings.get(name) for name in CROP_SETTINGS],
        'sources': [[str(Path(source).resolve()), stamp(Path(source))] for source in sources],
    }


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def record(work, fingerprint):
    data = {'key': fingerprint, 'products': [stamp(work / name) for name in PRODUCTS]}
    pending = work / (CHECKPOINT + '.tmp')
    pending.write_text(json.dumps(data), encoding='utf-8')
    pending.replace(work / CHECKPOINT)


def matches(checkpoint, paths, fingerprint):
    try:
        saved = read(checkpoint)
        return saved['key'] == fingerprint and saved['products'] == [stamp(path) for path in paths]
    except (OSError, ValueError, KeyError, TypeError):
        return False


def legacy_matches(work, job, geom, metric, fingerprint):
    # Older H-twin releases wrote these intermediates before invoking ArcGIS.
    # Require the user's specific failed attempt, its exact AOI and its output
    # timestamps so a later job's shared work files cannot be adopted.
    try:
        settings_file = job / 'settings.json'
        old_settings = read(settings_file)
        if [old_settings.get(name) for name in CROP_SETTINGS] != fingerprint['settings']:
            return False
        log = job / 'process.log'
        if read(job / 'state.json')['status'] != 'failed':
            return False
        log_tail = log.read_text(encoding='utf-8', errors='replace')[-16000:]
        if 'prepare_hgac_inputs.py' not in log_tail or 'subprocess.CalledProcessError' not in log_tail:
            return False
        began = settings_file.stat().st_mtime_ns
        ended = log.stat().st_mtime_ns
        for name in PRODUCTS:
            if not began <= stamp(work / name)[1] <= ended:
                return False
        if any(identity[1] > began for _, identity in fingerprint['sources']):
            return False
        from pyproj import CRS
        from shapely.geometry import shape
        import laspy

        report = read(work / 'report.json')
        if not shape(report['aoi_geometry']).equals_exact(geom, 0):
            return False
        if CRS.from_wkt(report['crop_crs']) != metric:
            return False
        sources = [str(Path(item['path']).resolve()) for item in report['source_tiles']]
        if sources != [source for source, _ in fingerprint['sources']]:
            return False
        if not read(work / RASTER_REPORT)['ground_cell_coverage']:
            return False
        with laspy.open(work / PRODUCTS[0]) as reader:
            return reader.header.point_count == report['retained_points'] > 0
    except (OSError, ValueError, KeyError, TypeError):
        return False


def reuse(work, job, geom, metric, fingerprint, limit):
    paths = [work / name for name in PRODUCTS]
    saved = work / CHECKPOINT
    if matches(saved, paths, fingerprint):
        report = read(work / 'report.json')
    elif job is not None:
        snapshot = [job / 'live/crop.laz', *[job / 'downloads' / Path(name).name for name in PRODUCTS[1:]]]
        if matches(job / CHECKPOINT, snapshot, fingerprint):
            saved.unlink(missing_ok=True)
            for source, target in zip(snapshot, paths):
                target.parent.mkdir(parents=True, exist_ok=True)
                temporary = target.with_name(target.name + '.restore')
                try:
                    shutil.copy2(source, temporary)
                    temporary.replace(target)
                finally:
                    temporary.unlink(missing_ok=True)
            report = read(work / 'report.json')
        else:
            attempts = [job]
            original = job / 'retry_origin.txt'
            if original.is_file():
                identity = original.read_text(encoding='ascii').strip()
                if len(identity) == 32 and all(c in '0123456789abcdef' for c in identity):
                    attempts.append(job.parent / identity)
            if not any(legacy_matches(work, attempt, geom, metric, fingerprint) for attempt in attempts):
                return None
            report = read(work / 'report.json')
    else:
        return None
    if limit and report['retained_points'] > limit:
        raise ValueError('Saved crop exceeds point limit; increase the limit or draw a smaller area.')
    record(work, fingerprint)
    print(f"Reusing saved LiDAR crop and rasters ({report['retained_points']:,} points).", flush=True)
    return report
