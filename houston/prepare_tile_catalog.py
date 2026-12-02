"""Create the merged Houston tile shapefile and cache project-specific cloud paths."""
import argparse
import json
from pathlib import Path
import geopandas as gpd
from tile_indexes import DEFAULT_TILE_INDEXES,index_paths,read_indexes
from lidar_catalog import file_locations,tile_key


def build_catalog(sources,output,refresh=False):
    output=Path(output);output.mkdir(parents=True,exist_ok=True)
    paths=index_paths(sources);stamp=[]
    for path in paths:
        if not path.is_file():raise FileNotFoundError(f'Tile-index file unavailable: {path}')
        for file in sorted(path.parent.glob(path.stem+'.*')):stamp.append([str(file),file.stat().st_mtime_ns,file.stat().st_size])
    metadata=output/'catalog.json';merged=output/'Houston_All_Tiles.shp'
    try:previous=json.loads(metadata.read_text())
    except (OSError,ValueError):previous={}
    complete=all(merged.with_suffix(s).exists() for s in ('.shp','.shx','.dbf','.prj'))
    if not complete or previous.get('schema_version')!=2 or previous.get('source_stamps')!=stamp:
        print('Merging Houston tile-index shapefiles (source files unchanged)',flush=True)
        tiles=read_indexes(paths)
        if not len(tiles):raise ValueError('Tile indexes contain no usable polygons')
        if not tiles.geometry.is_valid.all():raise ValueError('Tile index has invalid polygons; repair the source geometry before merging')
        if not tiles.geometry.geom_type.isin(['Polygon','MultiPolygon']).all():raise ValueError('Tile indexes must contain polygon geometry')
        for column in ('tile_lidar_folder','tile_index_source','tile_project'):
            if tiles[column].astype(str).str.len().max()>254:raise ValueError('Source metadata exceeds shapefile 254-character field limit')
        target=gpd.GeoDataFrame({'Name':tiles['Name'].astype(str),'PROJECT':tiles['tile_project'],
          'LAZ_DIR':tiles['tile_lidar_folder'],'SRC_INDEX':tiles['tile_index_source']},geometry=tiles.geometry,crs=4326)
        target=target.to_crs(gpd.read_file(paths[0],rows=0).crs)
        target.to_file(merged,driver='ESRI Shapefile',encoding='UTF-8')
        previous={'schema_version':2,'source_stamps':stamp,'tile_count':len(target),'source_count':len(paths)}
        metadata.write_text(json.dumps(previous,indent=2))
        print(f'Merged {len(target):,} tile polygons → {merged}',flush=True)
    else:print(f'Reusing merged tile shapefile: {merged}',flush=True)
    tiles=read_indexes(merged)
    roots=tiles['tile_lidar_folder'].unique().tolist()
    if any(not r for r in roots):raise ValueError('Cannot determine source cloud folders; provide LAZ_DIR in source indexes')
    locations=file_locations(roots,output/'lidar_locations.json',refresh)
    resolved=[]
    for _,row in tiles.iterrows():
        root=str(Path(row['tile_lidar_folder']).resolve());matches=locations[root]['files'].get(tile_key(row['Name']),[])
        resolved.append({'tile_name':row['Name'],'project':row['tile_project'],'lidar_folder':root,
          'point_cloud_paths':matches,'status':'unique' if len(matches)==1 else 'missing' if not matches else 'ambiguous'})
    # Cache points to the real block-specific source; no LAS/LAZ is copied or decompressed.
    (output/'tile_paths.json').write_text(json.dumps(resolved,indent=2))
    print(f"Tile path lookup ready: {sum(r['status']=='unique' for r in resolved):,}/{len(resolved):,} tiles have one file",flush=True)
    return merged

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--refresh',action='store_true');p.add_argument('--output',default=str(Path(__file__).resolve().parent/'tile_catalog'));args=p.parse_args()
    build_catalog(DEFAULT_TILE_INDEXES,args.output,args.refresh)
