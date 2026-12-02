"""Run with ArcGIS Pro Python: select overlapping SID files and export pilot GIS layers.
Only reads source data; writes small clips/configuration to houston/hgac_input.
"""
import argparse
import json
import os
from pathlib import Path
import time

ROOT = Path(__file__).resolve().parent
DEFAULT_IMAGERY = r'J:\Aerials\Aerials_2024\6_inch_Imagery\MrSID'
DEFAULT_BUILDINGS = r'F:\Test_Del\Digital_twin\Buildings\HGAC_Buildings_20261002_143456\05_footprints'
DEFAULT_SIDEWALKS = r'E:\DJoshi\Projects\Sidewalks\Data\Shapefile\Sidewalk_Buffer\Sidewalk_buffer_2ft'
DEFAULT_ROADS = r'F:\Test_Del\Digital_twin\Centreline\Block_3.shp'


def intersects(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]



def imagery_range_from_source(source_pixel_type, explicit_range=None):
    if explicit_range is not None:
        lo, hi = map(float, explicit_range)
        if not lo < hi:
            raise ValueError('--imagery-range MIN MAX must have MIN < MAX')
        return [lo, hi]
    if source_pixel_type == 'U8':
        return [0, 255]
    raise ValueError(
        f'Original SID pixel type is {source_pixel_type}; supply --imagery-range MIN MAX '
        'using the original imagery display range. Output TIFF bit depth alone is insufficient.'
    )


def files_below(root, extensions):
    root = Path(root)
    if not root.exists():
        raise FileNotFoundError(f'Path unavailable on this computer: {root}')
    if root.is_file():
        if root.suffix.lower() in extensions:
            return [root]
        raise ValueError(f'Unexpected file format: {root}')
    return sorted(p for directory, _, names in os.walk(root) for name in names
                  if (p := Path(directory) / name).suffix.lower() in extensions)


def vector_path(value, arcpy):
    if not value.strip():
        return None
    path = Path(value.strip().strip('"'))
    if not path.exists() and Path(str(path)+'.shp').exists():
        path = Path(str(path)+'.shp')
    return path if path.exists() or arcpy.Exists(str(path)) else None


def check_paths(args):
    import arcpy

    print(f'ArcGIS license preflight: {arcpy.ProductInfo()}', flush=True)
    imagery = Path(args.imagery)
    if not args.imagery.strip() or not (imagery.is_dir() or
            (imagery.is_file() and imagery.suffix.lower() == '.sid')):
        raise FileNotFoundError(f'Aerial imagery path unavailable: {args.imagery}')
    required = {'Sidewalks': args.sidewalks, 'Road centerlines': args.roads}
    if args.building_source == 'hgac_only':
        required['Building footprints'] = args.buildings
    for label, value in required.items():
        if vector_path(value, arcpy) is None:
            raise FileNotFoundError(f'{label} path unavailable: {value or "(blank)"}. Correct it under Data and processing settings.')
    print('Required GIS paths are accessible.', flush=True)


def run(args):
    try:
        import arcpy
    except ImportError as exc:
        raise RuntimeError('Run this script with ArcGIS Pro Python, not the standalone .venv. See RUN_HGAC_DATA.md.') from exc
    arcpy.env.overwriteOutput = True
    report_path = Path(args.pilot_report).resolve()
    if not report_path.exists():
        raise FileNotFoundError(f'{report_path} absent. First run usgs_pilot.py successfully for your LAZ.')
    report = json.loads(report_path.read_text(encoding='utf-8'))
    original_config_path = report_path.parent / 'config.json'
    if not original_config_path.exists():
        raise FileNotFoundError('LiDAR config missing: finish the LiDAR pilot before preparing these layers.')
    original = json.loads(original_config_path.read_text(encoding='utf-8'))
    if original.get('aoi_wgs84') != report['aoi_wgs84']:
        raise ValueError('LiDAR report and config have different AOIs. Finish a successful LiDAR run first.')
    out = ROOT / 'hgac_input'
    out.mkdir(exist_ok=True)
    gdb = out / 'clips.gdb'
    if not arcpy.Exists(str(gdb)):
        arcpy.management.CreateFileGDB(str(out), 'clips.gdb')
    west, south, east, north = report['aoi_wgs84']
    wgs = arcpy.SpatialReference(4326)
    # Densify the geographic rectangle before projecting to each dataset CRS.
    vertices = []
    for ax, ay, bx, by in [(west,south,east,south),(east,south,east,north),(east,north,west,north),(west,north,west,south)]:
        vertices.extend(arcpy.Point(ax+(bx-ax)*i/16, ay+(by-ay)*i/16) for i in range(16))
    vertices.append(vertices[0])
    aoi = arcpy.Polygon(arcpy.Array(vertices), wgs)
    if report.get('aoi_geometry'):
        aoi = arcpy.AsShape(report['aoi_geometry'], False)
    aoi_fc = str(gdb / 'pilot_aoi')
    arcpy.management.CopyFeatures([aoi], aoi_fc)
    audit = {'pilot_report':str(report_path), 'aoi_wgs84':report['aoi_wgs84'],
             'source_tile':report['source_tile'], 'imagery':[], 'layers':{}, 'warnings':[], 'transformations':[]}

    def sr_known(sr, path):
        if sr is None or sr.name.lower() in ('unknown','unknown coordinate system'):
            raise ValueError(f'Unknown CRS: {path}. Define it from source metadata before running.')

    def project(geom, sr):
        transforms = arcpy.ListTransformations(geom.spatialReference, sr, geom.extent)
        transformation = transforms[0] if transforms else ''
        if transformation:
            item = {'from':geom.spatialReference.name,'to':sr.name,'transformation':transformation}
            if item not in audit['transformations']:audit['transformations'].append(item)
        return geom.projectAs(sr, transformation) if transformation else geom.projectAs(sr)

    def extent_array(ext):
        return [ext.XMin,ext.YMin,ext.XMax,ext.YMax]

    cache_path = out / 'sid_extent_index.json'
    try:
        cache = json.loads(cache_path.read_text(encoding='utf-8'))
    except (OSError, ValueError):cache = {}
    root_key = os.path.normcase(os.path.abspath(args.imagery))
    cached_paths = []
    for name in cache:
        try:
            if os.path.commonpath([root_key,os.path.normcase(os.path.abspath(name))]) == root_key:
                cached_paths.append(Path(name))
        except ValueError:
            pass
    use_cached = bool(cached_paths) and not args.refresh_sid_index
    sid_files = sorted(cached_paths) if use_cached else files_below(args.imagery, {'.sid'})
    if not sid_files:
        raise FileNotFoundError(f'No SID files found under {args.imagery}')
    if not use_cached:
        found = {str(p) for p in sid_files}
        for path in cached_paths:
            if str(path) not in found:cache.pop(str(path),None)
    selected = []
    raster_errors = []
    projected_by_crs = {}
    audit['sid_index_mode'] = 'cached extent search; validate matching files only' if use_cached else 'folder scan / index refresh'
    print(f'SID lookup: {len(sid_files):,} '+('cached extents (no full folder/header rescan)' if use_cached else 'files; building/refreshing extent index'),flush=True)

    def describe_entry(path, stamp):
        desc = arcpy.Describe(str(path));sr = desc.spatialReference;sr_known(sr,path)
        return {'stamp':stamp,'crs_wkt':sr.exportToString(),'extent':extent_array(desc.extent)}

    def projected_for(entry):
        wkt = entry['crs_wkt']
        if wkt not in projected_by_crs:
            sr = arcpy.SpatialReference();sr.loadFromString(wkt)
            projected_by_crs[wkt] = project(aoi,sr)
        return projected_by_crs[wkt]

    for count,path in enumerate(sid_files,1):
        try:
            entry = cache.get(str(path))
            if not use_cached or entry is None:
                stat=path.stat();stamp=[stat.st_size,stat.st_mtime_ns]
                if not entry or entry['stamp']!=stamp:
                    entry=describe_entry(path,stamp);cache[str(path)]=entry
            projected=projected_for(entry)
            if intersects(entry['extent'],extent_array(projected.extent)):
                # Revalidate only candidate files during normal cached searches.
                stat=path.stat();stamp=[stat.st_size,stat.st_mtime_ns]
                if entry['stamp']!=stamp:
                    entry=describe_entry(path,stamp);cache[str(path)]=entry;projected=projected_for(entry)
                if intersects(entry['extent'],extent_array(projected.extent)):
                    selected.append((path,projected));print(f'Overlap: {path}',flush=True)
        except Exception as exc:
            raster_errors.append({'path':str(path),'error':str(exc)})
            print(f'Cannot inspect {path.name}: {exc}',flush=True)
        if not use_cached and count%25==0:
            cache_path.write_text(json.dumps(cache,indent=2))
            print(f'Checked {count:,}/{len(sid_files):,} SID extents',flush=True)
    cache_path.write_text(json.dumps(cache,indent=2))
    if use_cached:
        audit['warnings'].append('SID extent cache reused. Use --refresh-sid-index after imagery files are added, removed, moved, or their spatial coverage changes.')
    audit['raster_inspection_errors'] = raster_errors
    if not selected:
        (out/'selection_report.json').write_text(json.dumps(audit,indent=2))
        raise ValueError('No readable SID extent overlaps this pilot. Check mounted drives, SID CRS, and raster inspection errors in selection_report.json.')
    (out/'selected_sid_files.txt').write_text('\n'.join(str(p) for p,_ in selected)+'\n',encoding='utf-8')
    if raster_errors:
        audit['warnings'].append(f'{len(raster_errors)} SID files could not be inspected; selection may be incomplete.')
    aerial_paths = []
    display_ranges = []
    for index,(path,projected) in enumerate(selected):
        clip_polygon = str(gdb / f'imagery_aoi_{index}')
        arcpy.management.CopyFeatures([projected],clip_polygon)
        target = out / f'aerial_{index:03}.tif'
        print(f'Exporting small imagery clip from {path.name}',flush=True)
        # Preserve source nodata; never force zero-valued imagery pixels to nodata.
        arcpy.management.Clip(str(path),'#',str(target),clip_polygon,'#','ClippingGeometry','NO_MAINTAIN_EXTENT')
        raster = arcpy.Raster(str(target))
        if raster.bandCount<3:
            raise ValueError(f'{path.name} has {raster.bandCount} bands; specify a color-rendered RGB export.')
        source_pixel_type = arcpy.Raster(str(path)).pixelType
        display_range = imagery_range_from_source(source_pixel_type, args.imagery_range)
        display_ranges.append(display_range)
        print(f'Original SID: {source_pixel_type}; clipped TIFF: {raster.pixelType}; display range: {display_range}', flush=True)
        if source_pixel_type != raster.pixelType:
            audit['warnings'].append(f'{path.name}: pixel type changed {source_pixel_type} -> {raster.pixelType} during clipping; original source display range retained.')
        aerial_paths.append(str(target.resolve()))
        audit['imagery'].append({'source_sid':str(path),'clip':str(target),'bands':raster.bandCount,
                                  'pixel_type':raster.pixelType,'source_pixel_type':source_pixel_type,'display_range':display_range,'source_crs':projected.spatialReference.name})

    def candidates(value):
        path = vector_path(value, arcpy)
        if path is None:raise FileNotFoundError(f'Vector path unavailable: {value}')
        if arcpy.Exists(str(path)) and not path.is_dir():return [str(path)]
        if path.suffix.lower()=='.gdb':
            return [os.path.join(workspace,name) for workspace,_,names in arcpy.da.Walk(str(path),datatype='FeatureClass') for name in names]
        sources=[str(p) for p in files_below(path,{'.shp'})]
        # Include feature classes nested in file geodatabases, if present.
        for directory,dirs,_ in os.walk(path):
            for name in list(dirs):
                if name.lower().endswith('.gdb'):
                    geodb=os.path.join(directory,name)
                    sources.extend(os.path.join(workspace,n) for workspace,_,names in arcpy.da.Walk(geodb,datatype='FeatureClass') for n in names)
                    dirs.remove(name)
        if not sources:raise ValueError(f'No shapefile/file-geodatabase feature classes found: {path}')
        return sorted(set(sources))

    def export_layer(value, kind, allowed):
        sources=candidates(value);clips=[];items=[]
        for index,source in enumerate(sources):
            desc=arcpy.Describe(source)
            if desc.shapeType not in allowed:
                items.append({'source':source,'skipped_geometry':desc.shapeType});continue
            sr=desc.spatialReference;sr_known(sr,source)
            geometry=project(aoi,sr)
            if not intersects(extent_array(desc.extent),extent_array(geometry.extent)):continue
            projected_fc=str(gdb/f'{kind}_aoi_{index}')
            arcpy.management.CopyFeatures([geometry],projected_fc)
            target=str(gdb/f'{kind}_clip_{index}')
            arcpy.analysis.Clip(source,projected_fc,target)
            n=int(arcpy.management.GetCount(target)[0])
            items.append({'source':source,'features_in_pilot':n,'shape_type':desc.shapeType})
            if n:clips.append(target)
        audit['layers'][kind]={'sources_checked':len(sources),'intersections':items}
        if not clips:
            audit['warnings'].append(f'No {kind} feature intersects the selected area; layer omitted.')
            print(f'{kind}: no intersecting features',flush=True);return None
        shape_types={arcpy.Describe(p).shapeType for p in clips}
        if len(shape_types)>1:
            raise ValueError(f'{kind} mixes polygon and line sources. Select one consistent source path.')
        merged=str(gdb/f'{kind}_merged')
        arcpy.management.Merge(clips,merged)
        arcpy.management.AddField(merged,'PILOT_ID','TEXT',field_length=80)
        with arcpy.da.UpdateCursor(merged,['OID@','PILOT_ID']) as cursor:
            for row in cursor:
                row[1]=f'{kind}_{row[0]}';cursor.updateRow(row)
        fields=[{'name':f.name,'type':f.type} for f in arcpy.ListFields(merged)]
        audit['layers'][kind]['fields']=fields
        target=out/f'{kind}.geojson'
        arcpy.conversion.FeaturesToJSON(merged,str(target),format_json='NOT_FORMATTED',geoJSON='GEOJSON',outputToWGS84='WGS84')
        count=int(arcpy.management.GetCount(merged)[0]);audit['layers'][kind]['output_count']=count
        audit['layers'][kind]['output']=str(target)
        print(f'{kind}: exported {count} features to {target}',flush=True)
        return str(target.resolve()),[f['name'] for f in fields]

    buildings=None
    if args.building_source != 'overture_only':
        try:
            buildings=export_layer(args.buildings,'buildings',{'Polygon'})
        except FileNotFoundError as exc:
            if args.building_source == 'hgac_only':raise
            audit['warnings'].append('H-GAC buildings unavailable: '+str(exc))
            print('H-GAC building path unavailable; Overture fallback will be checked.',flush=True)
        except ValueError as exc:
            if args.building_source != 'hgac_first' or not str(exc).startswith('No shapefile/file-geodatabase'):raise
            audit['warnings'].append('H-GAC footprint folder contains no vector datasets; Overture fallback requested.')
    sidewalks=export_layer(args.sidewalks,'sidewalks',{'Polygon','Polyline'})
    roads=export_layer(args.roads,'roads',{'Polyline','Polygon'})
    config=dict(original)
    config['name']='H-GAC pilot · 2024 aerial imagery + buildings + sidewalks + roads + LiDAR'
    config.pop('naip',None)
    if any(r != display_ranges[0] for r in display_ranges):
        raise ValueError('Overlapping imagery has different display ranges; supply one common --imagery-range or normalize clips separately')
    config['imagery']={'paths':aerial_paths,'rgb_bands':args.rgb_bands,'value_range':display_ranges[0]}
    def vector_config(item,kind,default_width):
        if not item:return None
        return {'path':item[0],'width_field':None,'width_unit':'m','default_width_m':default_width}
    config['roads']=vector_config(roads,'roads',args.road_width_m)
    config['sidewalks']=vector_config(sidewalks,'sidewalks',args.sidewalk_width_m)
    if buildings:
        from building_sources import height_settings
        field,unit,kind=height_settings(buildings[1],args.height_field,args.height_unit,args.height_kind)
        config['buildings']={'path':buildings[0],'id_field':'PILOT_ID','height_field':field,
            'height_unit':unit,'height_kind':kind,'default_height_m':8,'footprint_source':'H-GAC'}
        audit['building_height_mapping']={'field':field,'unit':unit,'kind':kind}
        print('Building height mapping: '+str(audit['building_height_mapping']),flush=True)
        if not field:
            audit['warnings'].append('No unambiguous source height field; DSM-DTM used where valid, otherwise 8 m DISPLAY fallback.')
    else:config['buildings']=None
    # LiDAR rasters were relative to pilot_output/config.json; make them absolute here.
    for layer in ('dtm','dsm','canopy'):
        if config.get(layer):
            item=dict(config[layer]);item['paths']=[str((original_config_path.parent/p).resolve()) for p in item['paths']];config[layer]=item
    config['output']=str((ROOT/'web'/'data').resolve())
    config['hgac_preparation_report']=str((out/'selection_report.json').resolve())
    audit['warnings'].append('Road width defaults to 10 m unless overridden. Existing sidewalk polygons are displayed as supplied; their width is not replaced by a line buffer.')
    config_path=out/'config.json';config_path.write_text(json.dumps(config,indent=2))
    (out/'selection_report.json').write_text(json.dumps(audit,indent=2))
    print(f'Preparation complete. Selected {len(selected)} SID file(s).\nConfiguration: {config_path}',flush=True)
    return audit


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--pilot-report',default=str(ROOT/'pilot_output'/'report.json'))
    p.add_argument('--imagery',default=DEFAULT_IMAGERY);p.add_argument('--buildings',default=DEFAULT_BUILDINGS)
    p.add_argument('--sidewalks',default=DEFAULT_SIDEWALKS);p.add_argument('--roads',default=DEFAULT_ROADS)
    p.add_argument('--refresh-sid-index',action='store_true')
    p.add_argument('--building-source',choices=['hgac_first','hgac_only','overture_only'],default='hgac_first')
    p.add_argument('--height-field');p.add_argument('--height-unit',choices=['m','ft','us_survey_ft'])
    p.add_argument('--height-kind',choices=['above_ground','roof_elevation'],default='above_ground')
    p.add_argument('--road-width-m',type=float,default=10);p.add_argument('--sidewalk-width-m',type=float,default=.6096)
    p.add_argument('--rgb-bands',nargs=3,type=int,default=[1,2,3]);p.add_argument('--imagery-range',nargs=2,type=float)
    p.add_argument('--check-paths', action='store_true')
    args = p.parse_args()
    if args.check_paths:
        try:
            check_paths(args)
        except (OSError, ImportError) as exc:
            p.exit(1, f'GIS path preflight: {exc}\n')
    else:
        run(args)
