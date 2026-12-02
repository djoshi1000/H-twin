"""Color a cropped LAS/LAZ from valid RGB aerial pixels in their own CRS."""
import json
from pathlib import Path
import laspy
import numpy as np
import rasterio
from pyproj import CRS, Transformer
from lidar_io import read_lidar

RGB_FORMAT = {0:2, 1:3, 2:2, 3:3, 4:5, 5:5, 6:7, 7:7, 8:8, 9:10, 10:10}


def sample_rgb(x, y, source_crs, imagery, base):
    """Later valid sources win; masked/nodata/outside pixels never overwrite RGB."""
    x, y = np.asarray(x), np.asarray(y)
    rgb = np.zeros((len(x),3),dtype=np.uint8)
    valid = np.zeros(len(x),dtype=bool)
    source_index = np.full(len(x),-1,dtype=np.int32)
    bands = imagery.get('rgb_bands',[1,2,3])
    lo, hi = map(float,imagery.get('value_range',[0,255]))
    if len(bands)!=3 or not lo < hi:
        raise ValueError('Imagery needs three RGB bands and MIN < MAX')
    paths = imagery.get('paths',[])
    for index,path in enumerate(paths):
        file=(Path(base)/path).resolve()
        with rasterio.open(file) as raster:
            if raster.crs is None:raise ValueError(f'Aerial CRS missing: {file}')
            if any(b<1 or b>raster.count for b in bands):
                raise ValueError(f'RGB bands {bands} unavailable in {file}')
            tx,ty=Transformer.from_crs(source_crs,raster.crs,always_xy=True).transform(x,y)
            # Row/column mapping handles north-up and rotated affine grids.
            inverse=~raster.transform
            cols_float=inverse.a*tx+inverse.b*ty+inverse.c
            rows_float=inverse.d*tx+inverse.e*ty+inverse.f
            inside=np.isfinite(cols_float)&np.isfinite(rows_float)&(cols_float>=0)&(cols_float<raster.width)&(rows_float>=0)&(rows_float<raster.height)
            ids=np.flatnonzero(inside)
            if not len(ids):continue
            if raster.width*raster.height>64_000_000:
                raise ValueError('Colorization requires small prepared aerial clips, not full regional rasters')
            data=raster.read(bands,masked=True)
            rows=np.floor(rows_float[ids]).astype(int);cols=np.floor(cols_float[ids]).astype(int)
            values=data[:,rows,cols].T
            usable=~np.ma.getmaskarray(values).any(axis=1)&np.isfinite(np.ma.getdata(values)).all(axis=1)
            good=ids[usable]
            if not len(good):continue
            samples=np.ma.getdata(values)[usable].astype(np.float64)
            rgb[good]=np.rint(np.clip((samples-lo)/(hi-lo)*255,0,255)).astype(np.uint8)
            valid[good]=True;source_index[good]=index
    return rgb,valid,source_index


