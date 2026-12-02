"""Cached, viewport-filtered LiDAR tile-index outlines for the selection map."""
from pathlib import Path
import threading
import geopandas as gpd
import numpy as np
from shapely.geometry import box
from tile_indexes import index_paths,read_indexes

CACHE={}
LOCK=threading.Lock()


def tile_features(path,bounds,field='Name',limit=600):
    paths=index_paths(path)
    if len(bounds)!=4 or not all(np.isfinite(float(v)) for v in bounds):raise ValueError('Invalid map bounds')
    west,south,east,north=map(float,bounds)
    if not (-180<=west<east<=180 and -85<=south<north<=85):raise ValueError('Invalid map bounds')
    related=[]
    for path in paths:
        if not path.is_file():raise FileNotFoundError(f'Tile-index file unavailable: {path}')
        related.extend(path.parent.glob(path.stem+'.*') if path.suffix.lower()=='.shp' else [path])
    stamp=tuple(sorted((str(p),p.stat().st_mtime_ns,p.stat().st_size) for p in related))
    key=(tuple(map(str,paths)),field)
    with LOCK:
        if key not in CACHE or CACHE[key][0]!=stamp:
            data=read_indexes(paths,field)
            if len(CACHE)>=4:CACHE.pop(next(iter(CACHE)))
            CACHE[key]=(stamp,data)
        data=CACHE[key][1]
        indexes=data.sindex.query(box(west,south,east,north),predicate='intersects')
        total=len(indexes);subset=data.iloc[indexes[:limit]].copy()
    subset['tile_name']=subset[field].astype(str)
    if field!='tile_name':subset=subset[['tile_name','tile_project','tile_index_source','tile_lidar_folder','geometry']]
    result=__import__('json').loads(subset.to_json(drop_id=True))
    result.update(total_matches=total,truncated=total>limit,returned=len(subset),index_count=len(paths),coverage_bounds=data.total_bounds.tolist() if len(data) else None)
    return result
