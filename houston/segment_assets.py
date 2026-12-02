"""Optional tiled GroundingDINO + SAM aerial candidates, isolated from ArcGIS Python."""
import argparse
import json
from pathlib import Path
import subprocess

PROMPTS={'trees':'tree . tree crown .', 'roads':'road . roadway .'}


def preflight(settings):
    executable=Path(settings.get('segmentation_python',''))
    if not executable.is_file():raise ValueError('Select the optional segmentation environment Python executable.')
    classes=settings.get('segmentation_classes',[])
    if not isinstance(classes,list) or not classes or any(c not in PROMPTS for c in classes):
        raise ValueError('Select trees and/or roads for segmentation.')
    subprocess.run([str(executable),'-E','-c','import samgeo.text_sam, torch, rasterio, shapely, pyproj'],check=True,timeout=90)


def run_optional(root,geom,settings,context):
    out=root/'segmentation_output';out.mkdir(exist_ok=True)
    for pattern in ('ai_*.tif','ai_*.geojson','segmentation_report.json'):
        for old in out.glob(pattern):old.unlink()
    request=out/'request.json'
    request.write_text(json.dumps({'config':str(root/'hgac_input/config.json'),
        'aoi':geom.__geo_interface__,'classes':settings['segmentation_classes'],'output':str(out)}))
    print('Optional aerial segmentation started; first run downloads model weights.',flush=True)
    subprocess.run([settings['segmentation_python'],'-E','-X','utf8',str(root/'segment_assets.py'),
                    '--request',str(request)],check=True,timeout=3600)
    report=json.loads((out/'segmentation_report.json').read_text())
    import shutil
    for layer in report['layers']:
        shutil.copy2(out/layer['file'],root/'public_context_output'/layer['file'])
    context['layers'].extend(report['layers']);context['sources'].extend(report['sources'])
    context['notes'].append('AI road and tree polygons are unvalidated imagery candidates; pixel labels do not establish individual trees, road ownership, or accessibility.')
    return context


def mask_union(masks, height, width):
    import numpy as np
    if hasattr(masks,'detach'):masks=masks.detach().cpu().numpy()
    array=np.asarray(masks)
    if array.size==0:return np.zeros((height,width),dtype='uint8')
    array=array.reshape((-1,height,width))
    return np.any(array>0,axis=0).astype('uint8')


def segment(request, model=None):
    import numpy as np
    import rasterio
    from rasterio.windows import Window
    from rasterio.features import shapes
    from PIL import Image
    from pyproj import Transformer, CRS
    from shapely.geometry import shape, mapping
    from shapely.ops import transform, unary_union
    from shapely import make_valid
    cfg=json.loads(Path(request['config']).read_text());imagery=cfg['imagery']
    lo,hi=imagery['value_range'];bands=imagery.get('rgb_bands',[1,2,3])
    if hi<=lo:raise ValueError('Invalid imagery display range')
    out=Path(request['output']);out.mkdir(parents=True,exist_ok=True)
    aoi=shape(request['aoi']);center=aoi.centroid
    metric=CRS.from_proj4(f'+proj=aeqd +lat_0={center.y} +lon_0={center.x} +datum=WGS84 +units=m')
    to_metric=Transformer.from_crs(4326,metric,always_xy=True).transform
    to_wgs=Transformer.from_crs(metric,4326,always_xy=True).transform
    if not request['classes'] or any(c not in PROMPTS for c in request['classes']):raise ValueError('Unknown segmentation class')
    paths=[Path(p) if Path(p).is_absolute() else Path(request['config']).parent/p for p in imagery['paths']]
    total=0;windows=0
    for path in paths:
        with rasterio.open(path) as src:
            if not src.crs:raise ValueError('Imagery CRS missing')
            total+=src.width*src.height
            windows+=int(np.ceil(src.width/896))*int(np.ceil(src.height/896))*len(request['classes'])
    if total>80_000_000 or windows>256:raise ValueError('Segmentation chip/pixel cap exceeded; choose a smaller AOI')
    if model is None:
        from samgeo.text_sam import LangSAM
        model=LangSAM()
    candidates={c:[] for c in request['classes']};mask_files=[]
    for index,path in enumerate(paths):
        with rasterio.open(path) as src:
            tx=Transformer.from_crs(src.crs,metric,always_xy=True).transform
            masks={c:np.zeros((src.height,src.width),dtype='uint8') for c in request['classes']}
            for y in range(0,src.height,896):
                for x in range(0,src.width,896):
                    w=min(1024,src.width-x);h=min(1024,src.height-y);win=Window(x,y,w,h)
                    rgb=src.read(bands,window=win,masked=True)
                    valid=~np.any(np.ma.getmaskarray(rgb),axis=0)
                    if not valid.any():continue
                    image=np.clip((rgb.filled(lo).astype('float32')-lo)*255/(hi-lo),0,255).astype('uint8').transpose(1,2,0)
                    for cls in request['classes']:
                        result=model.predict(Image.fromarray(image),PROMPTS[cls],box_threshold=.3,
                            text_threshold=.25,return_results=True)
                        union=mask_union(result[0],h,w);union[~valid]=0
                        masks[cls][y:y+h,x:x+w]|=union
                    print(f'Segmentation imagery {index+1}/{len(paths)} chip x={x} y={y}',flush=True)
            for cls,mask in masks.items():
                target=out/f'ai_{cls}_{index:03}.tif';profile=src.profile.copy()
                profile.update(driver='GTiff',dtype='uint8',count=1,nodata=255,compress='deflate')
                valid_all=src.dataset_mask()>0
                mask[~valid_all]=255
                with rasterio.open(target,'w',**profile) as dst:
                    dst.write(mask,1);dst.update_tags(model='GroundingDINO + SAM',prompt=PROMPTS[cls],validation='unvalidated candidates')
                mask_files.append(target.name)
                for geometry,value in shapes(mask,mask=mask==1,transform=src.transform):
                    polygon=make_valid(transform(tx,shape(geometry))).simplify(.25,preserve_topology=True)
                    if polygon.area>=2:candidates[cls].append(polygon)
                    if len(candidates[cls])>20000:raise ValueError('Candidate cap exceeded; choose a smaller AOI')
    report={'model':'GroundingDINO + SAM via SAMGeo LangSAM','masks':mask_files,'layers':[],'sources':[],
            'notes':['Masks: 0 background, 1 candidate, 255 nodata. Overlapping imagery/chip detections are unioned.',
                     'No Houston accuracy claim. Road polygons may be discontinuous; tree polygons represent canopy patches, not a validated tree count.']}
    aoi_m=transform(to_metric,aoi)
    for cls,parts in candidates.items():
        merged=unary_union(parts).intersection(aoi_m) if parts else None
        polygons=[] if merged is None or merged.is_empty else [merged] if merged.geom_type=='Polygon' else list(merged.geoms)
        features=[{'type':'Feature','geometry':mapping(transform(to_wgs,p)),
                   'properties':{'category':cls,'area_m2':p.area,'validation':'unvalidated AI candidate'}}
                  for p in polygons if p.geom_type=='Polygon' and p.area>=2]
        file=out/f'ai_{cls}.geojson';file.write_text(json.dumps({'type':'FeatureCollection','features':features}))
        area=sum(f['properties']['area_m2'] for f in features)
        item={'id':'ai_'+cls,'name':'AI '+cls+' candidates','file':file.name,
              'color':'#228b22' if cls=='trees' else '#e18a16','note':'Unvalidated aerial segmentation; review before analysis.',
              'count':len(features),'attribution':'Local aerial imagery; GroundingDINO and SAM via SAMGeo'}
        report['layers'].append(item);report['sources'].append({**item,'status':'ok','clipped_features':len(features),
              'copyright':item['attribution'],'candidate_area_m2':area,'candidate_aoi_cover_pct':100*area/aoi_m.area})
    (out/'segmentation_report.json').write_text(json.dumps(report,indent=2))
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--request',required=True)
    args=parser.parse_args();segment(json.loads(Path(args.request).read_text()))
