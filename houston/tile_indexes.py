"""Read one or several tile indexes in a common CRS, retaining source provenance."""
from pathlib import Path
import re
import geopandas as gpd
import pandas as pd
from shapely import force_2d

DEFAULT_TILE_INDEXES=[rf'Q:\Lidar_2025\300203\TX_Houston_{i}_B24\{work}\metadata\spatial_metadata\contractor_provided\USGS_TX_Houston_{i}_B24_TileIndex.shp' for i,work in [(1,'300804'),(2,'300805'),(3,'300806'),(4,'300807')]]
DEFAULT_TILE_INDEXES[3]=DEFAULT_TILE_INDEXES[3].replace('USGS_TX_Houston_4','TX_Houston_4')


def index_paths(value):
    values=value if isinstance(value,(list,tuple)) else re.split(r'[;\r\n]+',str(value))
    paths=list(dict.fromkeys(str(v).strip().strip('"') for v in values if str(v).strip().strip('"')))
    if not paths:raise ValueError('Provide at least one LiDAR tile-index shapefile')
    return [Path(p).resolve() for p in paths]


def read_indexes(value,field='Name'):
    frames=[]
    for path in index_paths(value):
        if not path.is_file():raise FileNotFoundError(f'Tile-index file unavailable: {path}')
        data=gpd.read_file(path)
        if data.crs is None:raise ValueError(f'Tile-index CRS missing: {path}')
        if field not in data:raise ValueError(f'Tile-name field {field!r} missing in {path.name}; available: {list(data.columns)}')
        columns=[field,'geometry']+[name for name in ('PROJECT','LAZ_DIR','SRC_INDEX') if name in data]
        data=data[columns].to_crs(4326)
        data=data[~data.geometry.isna()&~data.geometry.is_empty].copy()
        data.geometry=force_2d(data.geometry.values)
        data['tile_index_source']=data['SRC_INDEX'].fillna(str(path)) if 'SRC_INDEX' in data else str(path)
        data['tile_project']=data['PROJECT'].fillna(path.stem) if 'PROJECT' in data else path.stem.replace('USGS_','').replace('_TileIndex','')
        inferred=str(path.parents[3]/'point_cloud/tilecls') if path.suffix.lower()=='.shp' and re.fullmatch(r'(?:USGS_)?TX_Houston_\d_B24_TileIndex',path.stem,re.IGNORECASE) else ''
        data['tile_lidar_folder']=data['LAZ_DIR'].fillna(inferred) if 'LAZ_DIR' in data else inferred
        frames.append(data)
    return gpd.GeoDataFrame(pd.concat(frames,ignore_index=True),crs=4326)
