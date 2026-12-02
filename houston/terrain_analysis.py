"""Nodata-aware terrain derivatives and explicitly approximate surface coverage."""
from pathlib import Path
import numpy as np
import geopandas as gpd
from shapely.geometry import GeometryCollection
from shapely.ops import unary_union


def terrain_derivatives(elevation,valid,dx,dy):
    z=np.asarray(elevation,dtype=float);valid=np.asarray(valid,dtype=bool)&np.isfinite(z)
    mask=np.zeros(z.shape,dtype=bool);gx=np.zeros(z.shape);gy=np.zeros(z.shape)
    if z.shape[0]>=3 and z.shape[1]>=3:
        mask[1:-1,1:-1]=(valid[1:-1,1:-1]&valid[:-2,1:-1]&valid[2:,1:-1]&valid[1:-1,:-2]&valid[1:-1,2:])
        gx[1:-1,1:-1]=(z[1:-1,2:]-z[1:-1,:-2])/(2*dx)
        gy[1:-1,1:-1]=(z[:-2,1:-1]-z[2:,1:-1])/(2*dy)
    magnitude=np.hypot(gx,gy)
    slope=np.full(z.shape,-9999,np.float32);slope[mask]=np.degrees(np.arctan(magnitude[mask]))
    aspect=np.full(z.shape,-9999,np.float32);nonflat=mask&(magnitude>1e-12)
    aspect[nonflat]=np.degrees(np.arctan2(-gx[nonflat],-gy[nonflat]))%360
    # Terrain-only hillshade: azimuth 315°, sun altitude 45°.
    az,alt=np.radians([315,45]);sun=[np.sin(az)*np.cos(alt),np.cos(az)*np.cos(alt),np.sin(alt)]
    illumination=(-gx*sun[0]-gy*sun[1]+sun[2])/np.sqrt(1+magnitude*magnitude)
    hillshade=np.full(z.shape,-9999,np.float32);hillshade[mask]=np.clip(illumination[mask],0,1)*255
    return slope,aspect,hillshade,mask


def surface_coverage(config,base,aoi,crs):
    surfaces={};details={};road_length=0;walk_boundary_length=0
    for layer in ('buildings','roads','sidewalks'):
        polygons=[];assumed=0;cfg=config.get(layer)
        if cfg:
            data=gpd.read_file((Path(base)/cfg['path']).resolve()).to_crs(crs)
            for _,row in data.iterrows():
                geom=row.geometry
                if geom is None or geom.is_empty:continue
                if geom.geom_type in ('LineString','MultiLineString'):
                    if layer=='roads':road_length+=geom.intersection(aoi).length
                    field=cfg.get('width_field');attribute=None
                    try:attribute=float(row[field]) if field and field in row else None
                    except (TypeError,ValueError):pass
                    if attribute is not None and np.isfinite(attribute):
                        from compiler import factor
                        width=attribute*factor(cfg.get('width_unit','m'))
                    else:width=float(cfg.get('default_width_m',10 if layer=='roads' else .6096))
                    if width<=0 or not np.isfinite(width):raise ValueError(f'Invalid {layer} width for coverage analysis')
                    geom=geom.buffer(width/2);assumed+=1
                if geom.geom_type in ('Polygon','MultiPolygon'):
                    if layer=='sidewalks':walk_boundary_length+=geom.boundary.intersection(aoi).length
                    polygons.append(geom.intersection(aoi))
        surfaces[layer]=unary_union(polygons) if polygons else GeometryCollection()
        details[layer]={'area_m2':float(surfaces[layer].area),'buffered_line_features':assumed}
    combined=unary_union(list(surfaces.values()))
    return {'building_cover_pct':float(surfaces['buildings'].area/aoi.area*100),'road_cover_pct':float(surfaces['roads'].area/aoi.area*100),
      'sidewalk_cover_pct':float(surfaces['sidewalks'].area/aoi.area*100),'combined_cover_pct':float(combined.area/aoi.area*100),
      'combined_area_m2':float(combined.area),'road_source_line_length_m':float(road_length),
      'sidewalk_polygon_boundary_length_m':float(walk_boundary_length),'layers':details,
      'method':'Union of clipped polygons and configured-width line buffers. Combined surface proxy is not a validated impervious-surface map.'}
