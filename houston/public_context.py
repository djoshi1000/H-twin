"""Bounded, cached public GIS context. No substitute geometry or invented attributes."""
import argparse
import copy
import datetime as dt
import hashlib
import json
from pathlib import Path
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from pyproj import CRS, Transformer
from shapely import force_2d, make_valid
from shapely.geometry import shape, mapping, box
from shapely.ops import transform

HGAC = 'https://gis.h-gac.com/arcgis/rest/services/'
HOUSTON = 'https://geohwp.houstontx.gov/arcgis/rest/services/'


def source(name, url, color, note, fields=()):
    return dict(name=name, url=url, color=color, note=note, fields=list(fields),
                attribution='Source publisher and copyright recorded in public_context_report.json')


SOURCES = {
    'parks': source('H-GAC parks', HGAC+'Parks/Parks_13co/MapServer/0', '#55aa55',
                    'Regional park polygons; map context, not canopy or public-access certification.'),
    'trees': source('Houston street-tree inventory', HOUSTON+'03_BaseData_External/Land_Base/FeatureServer/0', '#178050',
                    'Partial inventory; source description mentions May 2019 and a 2022 layer update. Markers show locations, not measured tree height.',
                    ('SPECIES','CAN_DIAM','ST_NAME')),
    'water': source('Houston water bodies', HOUSTON+'03_BaseData_External/Land_Base/FeatureServer/23', '#168dcc',
                    'Water polygons are cartographic context; no water level or flood simulation.'),
    'streams': source('Houston streams and ditches', HOUSTON+'03_BaseData_External/Land_Base/FeatureServer/5', '#2276b5',
                      'Mapped channels; no hydraulic connectivity or surveyed channel shape assumed.'),
    'wetlands': source('Houston wetlands', HOUSTON+'03_BaseData_External/Land_Base/FeatureServer/16', '#67b69b',
                       'Source vintage and mapping definitions must be checked; not a regulatory determination.'),
    'canopy2016': source('Houston canopy 2016', HOUSTON+'03_BaseData_External/Land_Base/FeatureServer/17', '#227c31',
                         'Historical canopy polygons from 2016; not current canopy height or individual trees.'),
    'parcels': source('Houston multi-county parcels', 'https://mycity2.houstontx.gov/gisweb01/rest/services/EGIS/HOUSTON_CITYINFO/MapServer/2', '#9671bc',
                      'Full HCAD and partial neighboring-county coverage per publisher. Parcel attributes do not identify individual roofs or wall materials.',
                      ('TAX_ID','COUNTY','TAX_YEAR','YR_IMPR','STATE_CLASS','LANDUSE_CD','LANDUSE_DSCR','TOTAL_BUILDING_AREA','SITE_ADDR_1')),
    'landuse2024': source('H-GAC land use 2024', HGAC+'Land_Use/Land_Use_Current_2024/MapServer/0', '#b59342',
                          'Land-use classifications and parcel-scale attributes; distinct from land cover and roof material.'),
    'metro_stops': source('H-GAC METRO bus stops', HGAC+'Ped_Bike/Public_Transits/MapServer/4', '#ef7b29',
                         'Static stop locations from the published GIS layer; not live arrivals.'),
    'metro_rail': source('H-GAC METRO light rail', HGAC+'Ped_Bike/Public_Transits/MapServer/6', '#be4261',
                        'Static light-rail alignment; not running trains or a rail simulation.'),
    'footprints_reference': source('H-GAC published footprint reference', HGAC+'Land_Use/Bulding_Footprints_13co/MapServer/0', '#c678d2',
                                   'Legacy Microsoft-derived layer according to service metadata. Comparison outline only; neither independent ground truth nor replacement for local footprints.'),
    'fema_flood': source('FEMA effective flood-hazard areas', 'https://hazards.fema.gov/arcgis/rest/services/public/NFHL/MapServer/28', '#488dc0',
                         'Effective mapped hazard zones, not event water depths or a local hydraulic model.',
                         ('FLD_ZONE','ZONE_SUBTY','SFHA_TF','DFIRM_ID','EFF_DATE')),
}


def catalog():
    return [dict(id=k, **v) for k,v in SOURCES.items()]


def request_json(url, params=None, timeout=20):
    """Read-only ArcGIS queries; bounded payload and explicit JSON error handling."""
    query=urlencode(params or {})
    # GET is adequate for metadata and batches of at most 200 IDs.
    req=Request(url+('?' + query if query else ''), headers={'User-Agent':'HGAC-Public-Context/1.0'})
    with urlopen(req,timeout=timeout) as response:
        body=response.read(25*1024*1024+1)
    if len(body)>25*1024*1024:raise ValueError('Service response exceeds 25 MiB; select a smaller area')
    result=json.loads(body)
    if not isinstance(result,dict):raise ValueError('Service returned an unexpected JSON value')
    if result.get('error'):raise RuntimeError(str(result['error']))
    return result


def geometry_from_doc(doc):
    if doc.get('type')=='Feature':doc=doc['geometry']
    if doc.get('type')=='FeatureCollection':
        from shapely import union_all
        geom=union_all([shape(f['geometry']) for f in doc.get('features',[])])
    else:geom=shape(doc)
    if geom.is_empty or not geom.is_valid or geom.geom_type not in ('Polygon','MultiPolygon'):
        raise ValueError('Public context requires a valid nonempty polygon AOI')
    w,s,e,n=geom.bounds
    if not (-98<=w<e<=-93 and 27<=s<n<=32):raise ValueError('AOI must be in the Houston regional pilot extent')
    center=geom.centroid
    crs=CRS.from_proj4(f'+proj=aeqd +lon_0={center.x} +lat_0={center.y} +datum=WGS84 +units=m')
    local=transform(Transformer.from_crs(4326,crs,always_xy=True).transform,geom)
    x0,y0,x1,y1=local.bounds
    if local.area>5e6 or (x1-x0)*(y1-y0)>5.5e6:raise ValueError('Public context AOI/grid exceeds 5 km2')
    return geom


def _vertices(value):
    if isinstance(value,(tuple,list)):
        if len(value)>=2 and isinstance(value[0],(int,float)):return 1
        return sum(_vertices(v) for v in value)
    return 0


def fetch_layer(identity, geom, cache_dir, refresh=False, max_features=10000, get=request_json):
    cfg=SOURCES[identity]
    signature=json.dumps({'schema':1,'id':identity,'url':cfg['url'],'aoi':mapping(geom)},sort_keys=True)
    key=hashlib.sha256(signature.encode()).hexdigest()
    cache=Path(cache_dir)/f'{key}.json';cache.parent.mkdir(parents=True,exist_ok=True)
    if not refresh and cache.exists() and time.time()-cache.stat().st_mtime<7*86400:
        saved=json.loads(cache.read_text(encoding='utf-8'))
        if saved['report']['source_features']<=max_features:
            saved['report']['cache_hit']=True
            return saved['geojson'],saved['report']
    metadata=get(cfg['url'],{'f':'json'})
    if 'geojson' not in metadata.get('supportedQueryFormats','').lower():
        raise ValueError('Source does not advertise GeoJSON queries')
    fields=[f['name'] for f in metadata.get('fields',[])]
    oid=metadata.get('objectIdField') or metadata.get('objectIdFieldName') or next((f['name'] for f in metadata.get('fields',[]) if f.get('type')=='esriFieldTypeOID'),None)
    if not oid:raise ValueError('Source has no object ID field')
    selected=[oid]+[f for f in (cfg['fields'] or fields) if f in fields and f!=oid and not f.lower().startswith(('shape','owner','mail_'))]
    w,s,e,n=geom.bounds
    spatial={'where':'1=1','geometry':json.dumps({'xmin':w,'ymin':s,'xmax':e,'ymax':n,'spatialReference':{'wkid':4326}}),
             'geometryType':'esriGeometryEnvelope','inSR':4326,'spatialRel':'esriSpatialRelIntersects'}
    ids=get(cfg['url']+'/query',dict(spatial,f='json',returnIdsOnly='true'))
    if ids.get('exceededTransferLimit'):raise ValueError('Object ID query is incomplete; reduce AOI')
    if not isinstance(ids.get('objectIds'),list) and ids.get('objectIds') is not None:raise ValueError('Invalid object ID response')
    if 'objectIds' not in ids:raise ValueError('Service did not return an object ID result')
    identities=sorted(set(ids.get('objectIds') or []))
    if len(identities)>max_features:raise ValueError(f'{len(identities)} source features exceeds {max_features}; reduce AOI')
    found=set();features=[];dropped=0;vertices=0
    batch=min(200,int(metadata.get('maxRecordCount') or 200))
    for start in range(0,len(identities),batch):
        wanted=identities[start:start+batch]
        result=get(cfg['url']+'/query',{'f':'geojson','objectIds':','.join(map(str,wanted)),
                    'outFields':','.join(selected),'outSR':4326,'returnGeometry':'true','returnZ':'false','returnM':'false'})
        if result.get('type')!='FeatureCollection' or result.get('exceededTransferLimit'):
            raise ValueError('Incomplete or invalid feature query')
        for feature in result.get('features',[]):
            props=feature.get('properties') or {};value=props.get(oid,feature.get('id'))
            if value not in wanted:raise ValueError('Returned object ID does not match requested batch')
            if value in found:continue
            found.add(value)
            if not feature.get('geometry'):dropped+=1;continue
            geometry=make_valid(force_2d(shape(feature['geometry']))).intersection(geom)
            if geometry.is_empty:continue
            coords=mapping(geometry);vertices+=_vertices(coords.get('coordinates',[]))
            if vertices>200000:raise ValueError('Clipped geometry exceeds 200000 vertices; reduce AOI')
            features.append({'type':'Feature','geometry':coords,'properties':{**props,'context_id':identity,'source_object_id':value}})
    if found!=set(identities):raise ValueError('Source changed or query omitted requested IDs; refresh/retry')
    geojson={'type':'FeatureCollection','features':features}
    report={'id':identity,**cfg,'status':'complete','source_features':len(identities),'clipped_features':len(features),
            'null_geometries':dropped,'vertices':vertices,'fetched_utc':dt.datetime.now(dt.timezone.utc).isoformat(),'cache_hit':False,
            'copyright':metadata.get('copyrightText',''),'source_description':metadata.get('description',''),
            'editing_info':metadata.get('editingInfo'), 'geometry_type':metadata.get('geometryType'),
            'fields':selected,'license_status':'See publisher terms; public query access is not a CC0 license'}
    temp=cache.with_suffix('.tmp');temp.write_text(json.dumps({'geojson':geojson,'report':report}),encoding='utf-8');temp.replace(cache)
    return geojson,report


def collect(doc, selected, output_dir, cache_dir, refresh=False, strict=False, get=request_json):
    if not isinstance(selected,list) or any(k not in SOURCES for k in selected):raise ValueError('Unknown public layer selection')
    geom=geometry_from_doc(doc);out=Path(output_dir);out.mkdir(parents=True,exist_ok=True)
    layers=[];reports=[]
    for identity in dict.fromkeys(selected):
        cfg=SOURCES[identity];print('Public context: '+cfg['name'],flush=True)
        try:
            data,report=fetch_layer(identity,geom,cache_dir,refresh,get=get)
            file=out/f'public_{identity}.geojson';file.write_text(json.dumps(data),encoding='utf-8')
            layers.append({'id':identity,'file':file.name,'name':cfg['name'],'color':cfg['color'],'note':cfg['note'],
                           'attribution':report['copyright'] or cfg['name'],'count':len(data['features'])})
        except Exception as exc:
            report={'id':identity,**cfg,'status':'failed','error':str(exc)}
            print('Public context unavailable: '+identity+' | '+str(exc),flush=True)
            if strict:raise
        reports.append(report)
    result={'schema_version':1,'aoi_geometry':mapping(geom),'layers':layers,'sources':reports,
            'notes':['Context overlays do not enter the core terrain/building/profile calculations.',
                     'Failed sources are not empty observations; see each status.',
                     'Tree locations are markers only. No tree height, traffic or water simulation is generated.']}
    (out/'public_context_report.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    return result


def attach_to_scene(output_dir, scene_dir):
    """Preserve exact WGS84 exports; attach planar display geometries to existing tiles."""
    output=Path(output_dir);scene=Path(scene_dir)
    report=json.loads((output/'public_context_report.json').read_text(encoding='utf-8'))
    path=scene/'manifest.json';manifest=json.loads(path.read_text())
    tx=Transformer.from_crs(4326,manifest['projection_wkt'],always_xy=True).transform
    datasets={}
    import shutil
    for layer in report['layers']:
        shutil.copy2(output/layer['file'],scene/layer['file'])
        data=json.loads((output/layer['file']).read_text(encoding='utf-8'))
        datasets[layer['id']]=[(f['properties'],transform(tx,shape(f['geometry']))) for f in data['features']]
    for entry in manifest['tiles']:
        tile_path=scene/entry['file'];tile=json.loads(tile_path.read_text());clip=box(*entry['bounds']);context=[]
        for layer in report['layers']:
            for props,geometry in datasets[layer['id']]:
                if not geometry.intersects(clip):continue
                clipped=geometry.intersection(clip)
                if clipped.is_empty:continue
                context.append({'id':layer['id'],'geometry':mapping(clipped),'properties':props})
        tile['public_context']=context
        tile_path.write_text(json.dumps(tile),encoding='utf-8')
    manifest['public_context']=report
    manifest['notes'].append('Public context is clipped to the AOI. Tree points and line/polygon overlays are map representations; no detailed tree, water or transport simulation is running.')
    path.write_text(json.dumps(manifest,indent=2),encoding='utf-8')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--aoi',required=True)
    p.add_argument('--layers',nargs='+',choices=sorted(SOURCES),required=True)
    p.add_argument('--output',default='houston/public_context_output');p.add_argument('--cache',default='houston/public_context_cache')
    p.add_argument('--refresh',action='store_true');p.add_argument('--strict',action='store_true')
    p.add_argument('--attach-scene',help='Optional existing compiled scene folder')
    args=p.parse_args();collect(json.loads(Path(args.aoi).read_text()),args.layers,args.output,args.cache,args.refresh,args.strict)
    if args.attach_scene:attach_to_scene(args.output,args.attach_scene)
