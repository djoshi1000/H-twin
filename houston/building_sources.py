"""Explicit H-GAC-first / Overture building selection and height-field inference."""
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import time

MODES = ('hgac_first', 'hgac_only', 'overture_only')


def height_settings(fields, field=None, unit=None, kind='above_ground'):
    lookup = {str(name).lower(): name for name in fields}
    if field:
        if field.lower() not in lookup:
            raise ValueError(f'Height field {field!r} absent. Available: {fields}')
        if unit not in ('m', 'ft', 'us_survey_ft'):
            raise ValueError('Select the height field unit explicitly.')
        return lookup[field.lower()], unit, kind
    # Only infer fields that name their unit. Generic HEIGHT / H_MEAN are ambiguous.
    for name, known_unit in [('height_m','m'), ('hgt_m','m'), ('height_ft','ft'), ('hgt_ft','ft')]:
        if name in lookup:
            return lookup[name], known_unit, 'above_ground'
    return None, 'm', 'above_ground'


def download_overture(geom, cache_dir):
    import geopandas as gpd
    from shapely import make_valid, force_2d
    from shapely.geometry import shape
    cache = Path(cache_dir); cache.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(geom.wkb).hexdigest()[:24]
    target = cache / (key + '.geojson')
    cached = target.exists() and time.time() - target.stat().st_mtime < 7*86400
    if not cached:
        if importlib.util.find_spec('overturemaps') is None:
            raise RuntimeError('Overture fallback needs the optional package: .venv\\Scripts\\python.exe -m pip install overturemaps')
        pending = cache / (key + '.pending.geojson')
        try:
            subprocess.run([sys.executable, '-E', '-X', 'utf8', '-m', 'overturemaps', 'download',
                            '--bbox=' + ','.join(map(str, geom.bounds)), '-f', 'geojson',
                            '--type=building', '-o', str(pending)], check=True, timeout=300)
            doc = json.loads(pending.read_text(encoding='utf-8'))
            if doc.get('type') != 'FeatureCollection': raise ValueError('Invalid Overture response')
            if len(doc['features']) > 20000: raise ValueError('Overture feature cap exceeded; use a smaller AOI')
            pending.replace(target)
        finally:
            pending.unlink(missing_ok=True)
    doc = json.loads(target.read_text(encoding='utf-8')); features = []
    for f in doc['features']:
        g = make_valid(force_2d(shape(f['geometry']))).intersection(geom)
        if g.is_empty or g.geom_type not in ('Polygon','MultiPolygon'): continue
        props = f.get('properties', {})
        features.append({'geometry': g, 'PILOT_ID': str(props.get('id', len(features))),
                         'height': props.get('height'), 'footprint_source': 'Overture',
                         'overture_sources': json.dumps(props.get('sources', []))})
    if not features: raise ValueError('No Overture building footprints intersect this AOI')
    return gpd.GeoDataFrame(features, crs=4326), {'source':'Overture', 'cache_hit':cached,
        'cache_file':str(target), 'downloaded_at':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime(target.stat().st_mtime)),
        'attribution':'Overture Maps Foundation and contributing sources; see overture_sources per feature.'}


def finalize_buildings(config_path, geom, settings, cache_dir):
    config_path = Path(config_path); cfg = json.loads(config_path.read_text())
    mode = settings.get('building_source', 'hgac_first')
    if mode not in MODES: raise ValueError('Unknown building source mode')
    use_overture = mode == 'overture_only' or (mode == 'hgac_first' and not cfg.get('buildings'))
    if use_overture:
        print('No usable H-GAC AOI footprints selected; downloading Overture.' if mode == 'hgac_first'
              else 'Using Overture building footprints.', flush=True)
        df, audit = download_overture(geom, cache_dir)
        target = config_path.parent/'buildings.geojson'; df.to_file(target, driver='GeoJSON')
        cfg['buildings'] = {'path':str(target.resolve()), 'id_field':'PILOT_ID', 'height_field':'height',
                            'height_unit':'m', 'height_kind':'above_ground', 'default_height_m':8,
                            'footprint_source':'Overture'}
    else:
        audit = {'source':'H-GAC' if cfg.get('buildings') else 'none',
                 'note':'H-GAC-first selects H-GAC for the AOI when any local footprints overlap; it does not fill local coverage gaps.'}
        if cfg.get('buildings'): cfg['buildings']['footprint_source'] = 'H-GAC'
    cfg['building_source_report'] = audit
    config_path.write_text(json.dumps(cfg, indent=2), encoding='utf-8')
    (config_path.parent/'building_source_report.json').write_text(json.dumps(audit, indent=2), encoding='utf-8')
    return audit
