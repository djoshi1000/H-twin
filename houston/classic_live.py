"""Provide classic viewer point records without persisting a colorized point product."""
from pathlib import Path
import json, math, shutil
import numpy as np
from pyproj import Transformer
from lidar_io import open_lidar
from colorize_lidar import sample_rgb
from point_display import RECORD

def read(p): return json.loads(p.read_text())
def save(p,obj): p.write_text(json.dumps(obj,allow_nan=False))
def blocks(crop,m,recipe):
    tx=Transformer.from_crs(recipe['crs'],m['projection_wkt'],always_xy=True)
    with open_lidar(crop) as reader:
        seen=0
        for pts in reader.chunk_iterator(100000):
            ix=np.arange((-seen)%recipe['stride'],len(pts),recipe['stride']);seen+=len(pts)
            sx,sy=np.asarray(pts.x)[ix],np.asarray(pts.y)[ix]
            x,y=tx.transform(sx,sy)
            yield sx,sy,x,y,np.asarray(pts.z)[ix],np.asarray(pts.classification)[ix]
def masks(x,y,size): return np.floor(x/size).astype(int),np.floor(y/size).astype(int)
def prepare(crop,report,out,limit,imagery,base):
    m=read(out/'manifest.json');total=report['retained_points']
    recipe=dict(crs=report['source_crs'],stride=max(1,math.ceil(total/limit)) if limit else 1,imagery={**imagery,'paths':[str((base/p).resolve()) for p in imagery['paths']]})
    counts={e['id']:0 for e in m['tiles']};colored=0
    for sx,sy,x,y,z,cls in blocks(crop,m,recipe):
        ix,iy=masks(x,y,m['tile_size_m'])
        for pair,ct in zip(*np.unique(np.column_stack((ix,iy)),axis=0,return_counts=True)):
            key=f'{pair[0]}_{pair[1]}'
            if key in counts: counts[key]+=int(ct)
    # QA uses every point even when the viewer is capped.
    with open_lidar(crop) as reader:
        for p in reader.chunk_iterator(100000):
            colored+=int(sample_rgb(p.x,p.y,recipe['crs'],recipe['imagery'],base)[1].sum())
    for e in m['tiles']:
        p=out/e['file'];obj=read(p);key=e['id'];obj['points']=dict(format='xyzrgbclass-valid-v1',file=key+'.points.bin',count=counts[key],record_bytes=17,has_rgb=True);save(p,obj)
    m['source_rgb_coverage_pct']=100*colored/total;m['point_color_mode']='aerial_rgb';m['counts']['lidar_display_points']=sum(counts.values());m['point_display']=dict(source_points=total,display_points=sum(counts.values()),stride=recipe['stride'],requested_limit=limit)
    save(out/'manifest.json',m);save(crop.parent/'live.json',recipe)
def snapshot(root,folder):
    live=folder/'live';live.mkdir();p=root/'pilot_output';recipe=read(p/'live.json');paths=[]
    for i,path in enumerate(recipe['imagery']['paths']):
        name=f'imagery-{i}'+Path(path).suffix;shutil.copy2(path,live/name);paths.append(name)
        for ext in ('.msk','.aux.xml'):
            side=Path(path+ext)
            if side.exists():shutil.copy2(side,live/(name+ext))
    recipe['imagery']['paths']=paths;save(live/'recipe.json',recipe)
    (p/'crop_30m.laz').replace(live/'crop.laz')
def serve_tile(handler,folder,key):
    live=folder/'live';d=folder/'web/data';m=read(d/'manifest.json')
    e=next((e for e in m['tiles'] if e['id']==key),None)
    if not e:return handler.send_error(404)
    recipe=read(live/'recipe.json');count=read(d/e['file'])['points']['count']
    handler.send_response(200);handler.send_header('Cache-Control','no-store');handler.send_header('Content-Type','application/octet-stream');handler.send_header('Content-Length',str(count*17));handler.end_headers()
    if not count:return
    a,b=map(int,key.split('_'))
    try:
        for sx,sy,x,y,z,cls in blocks(live/'crop.laz',m,recipe):
            ix,iy=masks(x,y,m['tile_size_m']);k=(ix==a)&(iy==b)
            if not k.any():continue
            rgb,valid,_=sample_rgb(sx[k],sy[k],recipe['crs'],recipe['imagery'],live)
            rec=np.empty(int(k.sum()),dtype=RECORD);rec['position']=np.column_stack([x[k],z[k]-m['elevation_origin_m'],-y[k]]);rec['rgb']=rgb;rec['class']=cls[k];rec['valid']=valid
            handler.wfile.write(rec.tobytes())
    except (ConnectionResetError,BrokenPipeError):pass
