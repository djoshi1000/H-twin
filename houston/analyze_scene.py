"""Analysis from full cropped LiDAR, analytical rasters and clipped vector data."""
import csv
import json
from pathlib import Path
import geopandas as gpd
import numpy as np
import rasterio
from rasterio.features import geometry_mask
from pyproj import Transformer
from shapely.geometry import shape,mapping,box
from shapely.ops import transform
from lidar_io import read_lidar
from compiler import factor
from terrain_analysis import terrain_derivatives,surface_coverage


def stats(values):
    values=np.asarray(values,dtype=float);values=values[np.isfinite(values)]
    if not len(values):return {'valid_count':0,'min':None,'max':None,'mean':None,'median':None,'p90':None}
    return {'valid_count':len(values),'min':float(values.min()),'max':float(values.max()),
      'mean':float(values.mean()),'median':float(np.median(values)),'p90':float(np.percentile(values,90))}


def write_csv(path,rows,fields):
    with Path(path).open('w',newline='',encoding='utf-8') as f:
        writer=csv.DictWriter(f,fieldnames=fields);writer.writeheader();writer.writerows(rows)


def sample_elevations(ds,x,y):
    samples=list(ds.sample(zip(x,y),masked=True))
    return np.array([np.nan if np.ma.getmaskarray(v)[0] or not np.isfinite(v[0]) else float(v[0]) for v in samples])


def profile_lines(geom):
    if geom.geom_type=='LineString':return [geom]
    if geom.geom_type=='MultiLineString':return list(geom.geoms)
    if geom.geom_type=='Polygon':return [geom.exterior]
    if geom.geom_type=='MultiPolygon':return [g.exterior for g in geom.geoms]
    return []


def profiles(path,layer,ds,spacing):
    data=gpd.read_file(path).to_crs(ds.crs);rows=[];summaries=[]
    geographic=Transformer.from_crs(ds.crs,4326,always_xy=True)
    for idx,row in data.iterrows():
        identity=str(row.get('PILOT_ID',idx))
        for part,line in enumerate(profile_lines(row.geometry)):
            if line.length<=0:continue
            if line.length/spacing>100_000:raise ValueError('Profile exceeds sampling limit')
            distances=np.unique(np.r_[np.arange(0,line.length,spacing),line.length])
            points=[line.interpolate(float(d)) for d in distances];x=[p.x for p in points];y=[p.y for p in points]
            z=sample_elevations(ds,x,y);lon,lat=geographic.transform(x,y)
            grades=np.full(len(z),np.nan)
            grades[1:]=(np.diff(z)/np.diff(distances))*100
            kind='polygon exterior boundary' if 'Polygon' in row.geometry.geom_type else 'source line'
            for i,d in enumerate(distances):
                rows.append({'layer':layer,'feature_id':identity,'part':part,'profile_kind':kind,'distance_m':float(d),
                  'longitude':float(lon[i]),'latitude':float(lat[i]),'elevation_m':float(z[i]) if np.isfinite(z[i]) else '',
                  'grade_to_previous_pct':float(grades[i]) if np.isfinite(grades[i]) else ''})
            summaries.append({'layer':layer,'feature_id':identity,'part':part,'profile_kind':kind,'length_m':float(line.length),
              'sample_count':len(z),'valid_elevation_count':int(np.isfinite(z).sum()),
              'max_abs_grade_pct':float(np.nanmax(abs(grades))) if np.isfinite(grades).any() else None})
    return rows,summaries


def analyze(root,settings=None):
    settings=settings or {};root=Path(root);work=root/'pilot_output';out=root/'analysis_output';out.mkdir(exist_ok=True)
    report=json.loads((work/'report.json').read_text());config=json.loads((root/'hgac_input/config.json').read_text())
    manifest=json.loads((root/'web/data/manifest.json').read_text())
    las=read_lidar(work/'crop_30m.laz');x=np.asarray(las.x);y=np.asarray(las.y);classes=np.asarray(las.classification)
    area=report['area_m2'];geom=shape(report.get('aoi_geometry') or mapping(box(*report['aoi_wgs84'])))
    summary={'area_m2':area,'point_count':len(las.points),'accepted_point_density_per_m2':len(las.points)/area,
      'class_counts':report['class_counts'],'ground_point_pct':float((classes==2).mean()*100),
      'unclassified_point_pct':float((classes==1).mean()*100),'rgb_coverage_pct':manifest['source_rgb_coverage_pct'],
      'selected_tile_names':report.get('tile_names',[]),'profiles':[],
      'limitations':['Statistics use all accepted cropped points, not the browser sample.',
       'Noise/withheld points were excluded before QA; percentages do not describe the full source tiles.',
       'DTM is cell-mean class-2 binning with nodata gaps, not a hydro-enforced/interpolated model.',
       'Building summaries describe clipped footprint parts; volume is a simple prism approximation.',
       'Road centerline width is a display default. Polygon sidewalk profiles follow the exterior boundary, not a surveyed sidewalk centerline.',
       'Grades use nearest DTM pixels and are screening estimates, not an accessibility compliance assessment.',
       'Vegetation-return cell coverage is not a validated canopy-cover map; DSM-DTM includes buildings.',
       'No point deduplication or vertical datum transformation is performed.']}
    with rasterio.open(work/'rasters/dtm.tif') as ds:
        local=transform(Transformer.from_crs(4326,ds.crs,always_xy=True).transform,geom)
        inside=geometry_mask([mapping(local)],out_shape=(ds.height,ds.width),transform=ds.transform,invert=True)
        dtm=ds.read(1,masked=True);valid=inside&~np.ma.getmaskarray(dtm)&np.isfinite(dtm.data)
        summary['ground_cell_coverage_pct']=float(valid.sum()/max(1,inside.sum())*100)
        summary['ground_elevation_m']=stats(dtm.data[valid])
        slope,aspect,hillshade,slope_mask=terrain_derivatives(dtm.data,valid,abs(ds.transform.a),abs(ds.transform.e))
        ground_stats=summary['ground_elevation_m']
        slope_stats=stats(slope[slope_mask])
        summary['terrain_analysis']={'relief_m':ground_stats['max']-ground_stats['min'] if ground_stats['valid_count'] else None,
          'slope_deg':slope_stats,'slope_cell_coverage_pct':float(slope_mask.sum()/max(1,inside.sum())*100),
          'slope_area_bins_pct':{label:float(((slope>=lo)&(slope<hi)&slope_mask).sum()/max(1,slope_mask.sum())*100)
            for label,lo,hi in [('0–2 degrees',0,2),('2–5 degrees',2,5),('5–10 degrees',5,10),('10–20 degrees',10,20),('20+ degrees',20,91)]},
          'method':'Central differences require a valid center and four neighbors. No filling across nodata. Aspect is downslope clockwise from north; flat aspect is nodata.'}
        derivative_meta=ds.profile;derivative_meta.update(dtype='float32',nodata=-9999,count=1)
        if not derivative_meta.get('tiled'):
            derivative_meta.pop('blockxsize',None);derivative_meta.pop('blockysize',None)
        for name,raster in [('slope_deg',slope),('aspect_deg',aspect),('hillshade',hillshade)]:
            with rasterio.open(out/(name+'.tif'),'w',**derivative_meta) as dest:dest.write(raster,1)
        summary['surface_coverage']=surface_coverage(config,root/'hgac_input',local,ds.crs)
        # Density grid and vegetation coverage are calculated from all cropped points.
        px,py=Transformer.from_crs(report['source_crs'],ds.crs,always_xy=True).transform(x,y)
        row,col=rasterio.transform.rowcol(ds.transform,px,py);col=np.asarray(col);row=np.asarray(row)
        good=(row>=0)&(row<ds.height)&(col>=0)&(col<ds.width)
        counts=np.zeros((ds.height,ds.width),np.uint32);veg=np.zeros_like(counts)
        np.add.at(counts,(row[good],col[good]),1)
        green=good&np.isin(classes,[3,4,5]);np.add.at(veg,(row[green],col[green]),1)
        pixel_area=abs(ds.transform.a*ds.transform.e-ds.transform.b*ds.transform.d)
        density=counts.astype(np.float32)/pixel_area;density[~inside]=-9999
        meta=ds.profile;meta.update(dtype='float32',nodata=-9999,count=1)
        if not meta.get('tiled'):
            meta.pop('blockxsize',None);meta.pop('blockysize',None)
        with rasterio.open(out/'point_density.tif','w',**meta) as dest:dest.write(density,1)
        summary['vegetation_return_cell_coverage_pct']=float(((veg>0)&inside).sum()/max(1,inside.sum())*100)
        green_ids=np.flatnonzero(green);ground=np.full(len(green_ids),np.nan)
        gr=row[green_ids];gc=col[green_ids];observed=valid[gr,gc]
        ground[observed]=dtm.data[gr[observed],gc[observed]]
        summary['vegetation_height_above_ground_m']=stats(np.asarray(las.z)[green_ids]*factor(report['vertical_unit'])-ground)
        rows=[]
        spacing=float(settings.get('profile_spacing_m',5))
        if not .5<=spacing<=100:raise ValueError('Profile spacing must be 0.5..100 meters')
        for layer in ('roads','sidewalks'):
            if config.get(layer):
                path=(root/'hgac_input'/config[layer]['path']).resolve()
                samples,features=profiles(path,layer,ds,spacing);rows+=samples;summary['profiles']+=features
        write_csv(out/'elevation_profiles.csv',rows,['layer','feature_id','part','profile_kind','distance_m','longitude','latitude','elevation_m','grade_to_previous_pct'])
    (out/'profile_samples.json').write_text(json.dumps(rows,allow_nan=False))
    buildings=[]
    for item in manifest['tiles']:
        tile=json.loads((root/'web/data'/item['file']).read_text())
        for building in tile['buildings']:
            footprint=shape(building['geometry']);height=building['height_m']
            buildings.append({'building_id':building['id'],'clipped_area_m2':footprint.area,'height_m':height,
              'height_source':building['height_source'],'footprint_source':building.get('footprint_source','configured'),'approx_prism_volume_m3':footprint.area*height})
    summary['buildings']={'count':len(buildings),'clipped_footprint_area_m2':sum(b['clipped_area_m2'] for b in buildings),
      'height_m':stats([b['height_m'] for b in buildings]),'height_sources':{}}
    for b in buildings:
        source=b['height_source'];summary['buildings']['height_sources'][source]=summary['buildings']['height_sources'].get(source,0)+1
    write_csv(out/'buildings.csv',buildings,['building_id','clipped_area_m2','height_m','height_source','footprint_source','approx_prism_volume_m3'])
    summary['quality_indicators']=[
      {'flagged':summary['unclassified_point_pct']>20,'message':f"Unclassified accepted crop returns: {summary['unclassified_point_pct']:.1f}% (review threshold >20%)."},
      {'flagged':summary['ground_point_pct']<5,'message':f"Ground accepted crop returns: {summary['ground_point_pct']:.1f}% (review threshold <5%)."},
      {'flagged':summary['accepted_point_density_per_m2']<2 or summary['accepted_point_density_per_m2']>50,'message':f"Accepted return density: {summary['accepted_point_density_per_m2']:.1f}/m² (screening range 2–50)."},
      {'flagged':summary['ground_cell_coverage_pct']<75,'message':f"Ground raster coverage: {summary['ground_cell_coverage_pct']:.1f}% (review threshold <75%)."},
      {'flagged':summary['rgb_coverage_pct']<95,'message':f"Aerial RGB coverage: {summary['rgb_coverage_pct']:.1f}% (review threshold <95%)."},
      {'flagged':summary['buildings']['height_sources'].get('default',0)>0,'message':f"Buildings using fallback display heights: {summary['buildings']['height_sources'].get('default',0)}."}]
    summary['limitations'] += ['Slope/aspect require valid neighboring ground cells; edge/gap cells are nodata. Hillshade is a terrain visualization at fixed sun azimuth/altitude, not a building/tree shadow simulation.',
      'Surface coverage uses footprint polygons and configured-width road/sidewalk buffers; it is an approximate surface proxy, not measured pavement or a validated impervious map.',
      'Quality flags use configurable-in-code screening thresholds on accepted crop returns; they are not a formal source-tile acceptance test.']
    (out/'summary.json').write_text(json.dumps(summary,indent=2,allow_nan=False))
    (out/'aoi.geojson').write_text(json.dumps({'type':'Feature','properties':{'area_m2':area},'geometry':mapping(geom)}))
    print(f'Analysis complete: {len(buildings)} buildings; {len(rows)} profile samples; full-cloud QA exported.',flush=True)
    return summary

if __name__=='__main__':
    analyze(Path(__file__).resolve().parent)
