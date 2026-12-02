"""AOI-limited, chunked LAS/LAZ binning. Not a production bare-earth interpolation."""
import argparse
from pathlib import Path
import json
import math
import laspy
import numpy as np
from pyproj import CRS, Transformer
import rasterio
from rasterio.transform import from_origin
from compiler import factor
from lidar_io import open_lidar


def convert(files, output, bbox, resolution=2, source_crs=None, vertical_unit='m', max_cells=25_000_000):
    if resolution <= 0:
        raise ValueError('resolution must be positive')
    west,south,east,north=bbox
    if not (-180 <= west < east <= 180 and -90 < south < north < 90):
        raise ValueError('Invalid AOI')
    lon,lat=(west+east)/2,(south+north)/2
    crs=CRS.from_proj4(f'+proj=aeqd +lat_0={lat} +lon_0={lon} +datum=WGS84 +units=m')
    to_metric=Transformer.from_crs(4326,crs,always_xy=True)
    # Densified geographic edges keep the crop boundary conservative.
    xs=np.r_[np.linspace(west,east,32),np.full(32,east),np.linspace(east,west,32),np.full(32,west)]
    ys=np.r_[np.full(32,south),np.linspace(south,north,32),np.full(32,north),np.linspace(north,south,32)]
    ax,ay=to_metric.transform(xs,ys)
    x0,y0=min(ax),min(ay);x1,y1=max(ax),max(ay)
    w,h=math.ceil((x1-x0)/resolution),math.ceil((y1-y0)/resolution)
    if w*h>max_cells:
        raise ValueError('AOI grid exceeds max_cells; increase resolution or shrink AOI')
    size=w*h
    sums=np.zeros(size,np.float64);counts=np.zeros(size,np.uint32);tops=np.full(size,-np.inf,np.float32)
    zfactor=factor(vertical_unit)
    accepted=0
    for file in files:
        with open_lidar(file) as reader:
            las_crs=reader.header.parse_crs() or source_crs
            if not las_crs:
                raise ValueError(f'{file}: CRS missing; specify --source-crs with a known EPSG code')
            transform=Transformer.from_crs(las_crs,crs,always_xy=True)
            to_wgs=Transformer.from_crs(las_crs,4326,always_xy=True)
            for points in reader.chunk_iterator(1_000_000):
                sx,sy=np.asarray(points.x),np.asarray(points.y)
                longitude,latitude=to_wgs.transform(sx,sy)
                selection=(longitude>=west)&(longitude<=east)&(latitude>=south)&(latitude<=north)
                if not selection.any():continue
                x,y=transform.transform(sx[selection],sy[selection]);z=np.asarray(points.z)[selection]*zfactor
                classes=np.asarray(points.classification)[selection]
                withheld=np.asarray(points.withheld)[selection].astype(bool)
                c=np.floor((x-x0)/resolution).astype(int);r=np.floor((y1-y)/resolution).astype(int)
                good=(c>=0)&(c<w)&(r>=0)&(r<h)&np.isfinite(z)&~withheld&~np.isin(classes,[7,18])
                ids=(r[good]*w+c[good]);zz=z[good];cls=classes[good]
                np.maximum.at(tops,ids,zz)
                ground=cls==2
                np.add.at(sums,ids[ground],zz[ground]);np.add.at(counts,ids[ground],1)
                accepted+=len(ids)
    dtm=np.full(size,-9999,np.float32);valid=counts>0;dtm[valid]=(sums[valid]/counts[valid]).astype(np.float32)
    dsm=np.where(np.isfinite(tops),tops,-9999).astype(np.float32)
    chm=np.full(size,-9999,np.float32);both=valid&np.isfinite(tops);chm[both]=np.maximum(0,dsm[both]-dtm[both])
    # Only vegetation classified returns contribute to a canopy raster in a separate pass.
    # CHM is named surface_height: it includes buildings and is NOT used as canopy automatically.
    output=Path(output);output.mkdir(parents=True,exist_ok=True)
    for name,data in [('dtm',dtm),('dsm',dsm),('surface_height',chm)]:
        with rasterio.open(output/f'{name}.tif','w',driver='GTiff',height=h,width=w,count=1,dtype='float32',
                           crs=crs,transform=from_origin(x0,y1,resolution,resolution),nodata=-9999,compress='deflate') as ds:
            ds.write(data.reshape(h,w),1)
    report={'accepted_points':accepted,'ground_cell_coverage':float(valid.mean()),'vertical_output_unit':'m',
            'ground_statistic':'mean class-2 returns per grid cell','surface_statistic':'maximum valid return',
            'warning':'Unobserved cells remain nodata. This is binning, not a hydro-enforced or interpolated DTM. surface_height includes buildings; supply a vegetation canopy height model separately.'}
    (output/'lidar_report.json').write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2));return report

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('files',nargs='+');p.add_argument('--output',required=True)
    p.add_argument('--bbox',nargs=4,type=float,required=True,metavar=('WEST','SOUTH','EAST','NORTH'))
    p.add_argument('--resolution',type=float,default=2);p.add_argument('--source-crs');p.add_argument('--vertical-unit',choices=['m','ft','us_survey_ft'],default='m')
    a=p.parse_args();convert(a.files,a.output,a.bbox,a.resolution,a.source_crs,a.vertical_unit)
