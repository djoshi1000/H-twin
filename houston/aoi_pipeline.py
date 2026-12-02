"""Polygon selection, multi-tile LiDAR cropping and the ArcGIS preparation workflow."""
import argparse
import copy
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import geopandas as gpd
import laspy
import numpy as np
from pyproj import CRS, Transformer
from shapely import intersects_xy,union_all
from shapely.geometry import shape, mapping
from shapely.ops import transform
from compiler import factor
from tile_indexes import read_indexes,DEFAULT_TILE_INDEXES
from lidar_catalog import tile_key,file_locations
from lidar_io import open_lidar
from lidar_to_rasters import convert
import lidar_checkpoint
from prepare_hgac_inputs import DEFAULT_IMAGERY, DEFAULT_BUILDINGS, DEFAULT_SIDEWALKS, DEFAULT_ROADS

ROOT=Path(__file__).resolve().parent
DEFAULTS={
 'tile_index':'\n'.join(DEFAULT_TILE_INDEXES),
 'lidar_folder':r'Q:\Lidar_2025\300203',
 'pro_python':r'C:\Program Files\ArcGIS\Pro\bin\Python\envs\arcgispro-py3\python.exe',
 'imagery':DEFAULT_IMAGERY,'buildings':DEFAULT_BUILDINGS,'sidewalks':DEFAULT_SIDEWALKS,'roads':DEFAULT_ROADS,
 'vertical_unit':'m','resolution':1.0,'max_area_km2':1.0,'max_points':0,'display_max_points':0,'refresh_sid_index':False,
 'building_source':'hgac_first','height_field':'','height_unit':'m','height_kind':'above_ground',
 'segmentation_enabled':False,'segmentation_python':'','segmentation_classes':['trees','roads'],'layer_symbols':{},
 'road_width_m':10.0,'profile_spacing_m':5.0,'public_layers':[],'refresh_public_context':False
}


def validate_aoi(doc, max_area_km2=1):
    if doc.get('type')=='FeatureCollection':
        features=doc.get('features',[])
        if not 1<=len(features)<=4:raise ValueError('Select between one and four tiles')
        parts=[shape(f['geometry']) for f in features]
        if any(g.geom_type not in ('Polygon','MultiPolygon') or not g.is_valid or g.is_empty for g in parts):raise ValueError('Draw a valid nonempty polygon or rectangle.')
        geom=union_all(parts)
    else:geom=shape(doc.get('geometry',doc) if doc.get('type')=='Feature' else doc)
    if geom.geom_type not in ('Polygon','MultiPolygon') or geom.is_empty or not geom.is_valid:
        raise ValueError('Draw a valid nonempty polygon or rectangle.')
    west,south,east,north=geom.bounds
    if not (-180<=west<east<=180 and -85<=south<north<=85):raise ValueError('Invalid longitude/latitude bounds')
    center=geom.centroid
    metric=CRS.from_proj4(f'+proj=aeqd +lat_0={center.y} +lon_0={center.x} +datum=WGS84 +units=m')
    local=transform(Transformer.from_crs(4326,metric,always_xy=True).transform,geom)
    # Bound the bounding grid as well as the polygon area (long narrow polygons).
    minx,miny,maxx,maxy=local.bounds
    if local.area>max_area_km2*1e6 or (maxx-minx)*(maxy-miny)>max_area_km2*1e6*1.1:
        raise ValueError(f'Area/bounding grid exceeds {max_area_km2:g} km²; draw a smaller area.')
    return geom,local,metric


def select_sources(geom, settings):
    folder=Path(settings['lidar_folder'])
    if not folder.is_dir():raise FileNotFoundError(f'LiDAR folder unavailable: {folder}')
    field=settings.get('tile_name_field','Name')
    tiles=read_indexes(settings['tile_index'],field)
    center=geom.centroid
    metric=CRS.from_proj4(f'+proj=aeqd +lat_0={center.y} +lon_0={center.x} +datum=WGS84 +units=m')
    query=gpd.GeoSeries([geom],crs=4326).to_crs(metric).iloc[0]
    candidates=tiles[tiles.geometry.intersects(geom)].to_crs(metric)
    selected=candidates[candidates.geometry.intersection(query).area>1e-6].copy()
    if selected.empty:raise ValueError('No LiDAR tile intersects the selected area')
    coverage=selected.geometry.union_all().intersection(query).area/query.area
    if coverage<.999:raise ValueError(f'Combined tile index covers only {coverage:.1%} of this area; draw within their coverage.')
    roots=[row['tile_lidar_folder'] or str(folder) for _,row in selected.iterrows()]
    catalog=file_locations(roots,ROOT/'tile_catalog/lidar_locations.json',settings.get('refresh_lidar_index',False))
    paths=[];names=[]
    for (_,row),root in zip(selected.iterrows(),roots):
        name=str(row[field]);key=str(Path(root).resolve())
        matches=catalog[key]['files'].get(tile_key(name),[])
        if len(matches)!=1 or not Path(matches[0]).is_file():
            raise ValueError(f"Tile {name} ({row['tile_project']}): expected one available LAS/LAZ in {root}, found {matches}. Refresh LiDAR filename index if files changed.")
        paths.append(matches[0]);names.append(name)
        print(f"Tile {name} | {row['tile_project']} -> {matches[0]}",flush=True)
    paths=list(dict.fromkeys(paths))
    print(f'Selected {len(paths)} LiDAR tiles: '+', '.join(names),flush=True)
    return paths,names,float(coverage)


def crop_sources(paths, local, metric, out, settings):
    header=laspy.LasHeader(point_format=6,version='1.4')
    header.scales=[.001,.001,.001];header.offsets=[local.centroid.x,local.centroid.y,0]
    header.add_crs(metric)
    count=0;classes={};source_stats=[];vertical_signature=None
    out=Path(out)
    with laspy.open(out,mode='w',header=header,do_compress=True,laz_backend=laspy.LazBackend.Laszip) as writer:
        for file in paths:
            n=0
            with open_lidar(file) as reader:
                crs=reader.header.parse_crs() or settings.get('source_crs')
                if crs is None:raise ValueError(f'CRS missing: {file}; set source_crs from known metadata')
                crs=CRS.from_user_input(crs)
                vertical=[s.to_wkt() for s in crs.sub_crs_list if s.is_vertical]
                if vertical_signature is None:vertical_signature=vertical
                elif vertical!=vertical_signature:raise ValueError('Selected tiles have different vertical CRS definitions; no vertical datum transformation is implemented.')
                tx=Transformer.from_crs(crs,metric,always_xy=True)
                for points in reader.chunk_iterator(500_000):
                    x,y=tx.transform(np.asarray(points.x),np.asarray(points.y))
                    keep=intersects_xy(local,x,y)&~np.asarray(points.withheld).astype(bool)&~np.isin(points.classification,[7,18])
                    if not keep.any():continue
                    k=int(keep.sum());count+=k;n+=k
                    if settings['max_points'] and count>settings['max_points']:raise ValueError('Crop exceeds point limit; draw a smaller area.')
                    merged=laspy.ScaleAwarePointRecord.zeros(k,header=header)
                    dimensions=set(points.point_format.dimension_names)
                    for dim in merged.point_format.dimension_names:
                        if dim in dimensions and dim not in ('X','Y','Z'):
                            merged[dim]=np.asarray(points[dim])[keep]
                    merged.x=x[keep];merged.y=y[keep];merged.z=np.asarray(points.z)[keep]*factor(settings['vertical_unit'])
                    writer.write_points(merged)
                    unique,counts=np.unique(merged.classification,return_counts=True)
                    for c,num in zip(unique,counts):classes[str(int(c))]=classes.get(str(int(c)),0)+int(num)
                    print(f'{Path(file).name}: retained {n:,}; total {count:,}',flush=True)
            source_stats.append({'path':str(file),'retained_points':n})
    if not count:raise ValueError('No accepted LiDAR points in selected polygon')
    return count,classes,source_stats


def clean_env():
    return {k:v for k,v in os.environ.items() if k.upper() not in ('PYTHONHOME','PYTHONPATH')}


def run(doc, settings, retry_from=None):
    settings={**DEFAULTS,**settings}
    resolution=float(settings['resolution'])
    if not .25<=resolution<=10:raise ValueError('Raster resolution must be between 0.25 and 10 meters')
    from building_sources import MODES
    if settings['building_source'] not in MODES:raise ValueError('Unknown building source mode')
    if settings.get('segmentation_enabled'):
        from segment_assets import preflight
        preflight(settings)
    prep=[settings['pro_python'],'-E','-X','utf8',str(ROOT/'prepare_hgac_inputs.py')]
    for name in ('imagery','buildings','sidewalks','roads'):
        prep.extend(['--'+name, settings[name]])
    prep.extend(['--building-source', settings['building_source']])
    subprocess.run([*prep,'--check-paths'],check=True,env=clean_env(),cwd=ROOT.parent)
    geom,local,metric=validate_aoi(doc,float(settings['max_area_km2']))
    work=ROOT/'pilot_output';work.mkdir(exist_ok=True)
    paths,names,coverage=select_sources(geom,settings)
    fingerprint=lidar_checkpoint.key(geom,metric,paths,settings)
    report=lidar_checkpoint.reuse(work,retry_from,geom,metric,fingerprint,settings['max_points'])
    bounds=list(geom.bounds)
    if report is None:
        (work/lidar_checkpoint.CHECKPOINT).unlink(missing_ok=True)
        count,classes,stats=crop_sources(paths,local,metric,work/'crop_30m.laz',settings)
        size=max(local.bounds[2]-local.bounds[0],local.bounds[3]-local.bounds[1])
        report={'source_tile':'; '.join(paths),'source_tiles':stats,'tile_names':names,'index_coverage':coverage,
          'center_wgs84':[geom.centroid.x,geom.centroid.y],'size_m':size,'area_m2':local.area,
          'retained_points':count,'class_counts':classes,'source_crs':metric.to_wkt(),'crop_crs':metric.to_wkt(),
          'vertical_unit':'m','aoi_wgs84':bounds,'aoi_geometry':mapping(geom),
          'notes':['Multi-tile crop normalized to local metric XY and meter Z; standard LAS format-6 dimensions retained. Source RGB/NIR and custom extra dimensions are not copied.',
                   'No vertical datum transformation or overlapping-tile point deduplication is performed. Check source metadata and QA.',
                   'Raster statistics use accepted points inside the exact polygon; unobserved cells stay nodata.']}
        (work/'report.json').write_text(json.dumps(report,indent=2))
        raster_report=convert([work/'crop_30m.laz'],work/'rasters',bounds,resolution,source_crs=metric,vertical_unit='m')
        if not raster_report['ground_cell_coverage']:raise ValueError('No class-2 ground raster coverage in AOI')
        lidar_checkpoint.record(work,fingerprint)
    config={'name':'H-GAC drawn area','aoi_wgs84':bounds,'tile_size_m':512,'texture_pixels':int(settings.get('texture_pixels',4096)),'terrain_cells':64,'max_tiles':64,
      'max_area_km2':settings['max_area_km2']*1.1,'output':str((ROOT/'web/data').resolve()),
      'buildings':None,'roads':None,'sidewalks':None,'imagery':None,'canopy':None,
      'dtm':{'paths':['rasters/dtm.tif'],'vertical_unit':'m','vertical_datum':'Check source metadata; no vertical transformation'},
      'dsm':{'paths':['rasters/dsm.tif'],'vertical_unit':'m'}}
    (work/'config.json').write_text(json.dumps(config,indent=2))
    prep+=['--road-width-m',str(settings['road_width_m'])]
    if settings.get('refresh_sid_index'):prep+=['--refresh-sid-index']
    if settings.get('imagery_range'):prep+=['--imagery-range',*[str(x) for x in settings['imagery_range']]]
    if settings.get('rgb_bands'):prep+=['--rgb-bands',*[str(x) for x in settings['rgb_bands']]]
    if settings.get('height_field'):
        prep+=['--height-field',settings['height_field'],'--height-unit',settings['height_unit'],'--height-kind',settings.get('height_kind','above_ground')]
    subprocess.run(prep,check=True,env=clean_env(),cwd=ROOT.parent)
    from building_sources import finalize_buildings
    finalize_buildings(ROOT/'hgac_input/config.json',geom,settings,ROOT/'overture_cache')
    subprocess.run([sys.executable,'-E','-X','utf8',str(ROOT/'build_hgac_scene.py'),'--display-max-points',str(settings.get('display_max_points',0))],check=True,env=clean_env(),cwd=ROOT.parent)
    from analyze_scene import analyze
    analyze(ROOT,settings)
    if settings.get('public_layers') or settings.get('segmentation_enabled'):
        from public_context import collect,attach_to_scene
        context=collect(mapping(geom),settings['public_layers'],ROOT/'public_context_output',ROOT/'public_context_cache',
                        bool(settings.get('refresh_public_context')))
        if settings.get('segmentation_enabled'):
            from segment_assets import run_optional
            context=run_optional(ROOT,geom,settings,context)
        for layer in context['layers']:
            layer['symbol']=settings.get('layer_symbols',{}).get(layer['id'], 'bus' if layer['id']=='metro_stops' else 'tree' if layer['id']=='trees' else 'circle')
        (ROOT/'public_context_output/public_context_report.json').write_text(json.dumps(context,indent=2),encoding='utf-8')
        attach_to_scene(ROOT/'public_context_output',ROOT/'web/data')
        print('Public context ready: '+str(len(context['layers']))+' layers; failed sources recorded separately',flush=True)
    return report

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--aoi',required=True);parser.add_argument('--settings',required=True);parser.add_argument('--retry-from',type=Path)
    args=parser.parse_args();run(json.loads(Path(args.aoi).read_text()),json.loads(Path(args.settings).read_text()),args.retry_from)
