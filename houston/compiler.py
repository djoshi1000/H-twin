"""Houston GIS -> independent, versioned spatial tiles. Never modifies source data."""
import argparse
import json
import math
from pathlib import Path
import shutil
import tempfile
import warnings

import geopandas as gpd
import numpy as np
import rasterio
from rasterio.warp import reproject, Resampling
from rasterio.transform import from_bounds
from pyproj import CRS, Transformer
from shapely.geometry import box, mapping
from shapely import make_valid
from PIL import Image

UNITS = {"m": 1.0, "ft": 0.3048, "us_survey_ft": 1200 / 3937}


def factor(unit):
    if unit not in UNITS:
        raise ValueError(f"Unknown unit {unit!r}; use m, ft, or us_survey_ft")
    return UNITS[unit]


def number(v, default):
    try:
        x = float(v)
        return x if math.isfinite(x) else default
    except (ValueError, TypeError):
        return default


def parts(geom, kind):
    if geom.is_empty:
        return []
    if geom.geom_type == kind:
        return [geom]
    return [p for g in getattr(geom, "geoms", []) for p in parts(g, kind)]


class Raster:
    def __init__(self, cfg, base, crs):
        self.cfg, self.crs = cfg or {}, crs
        self.sources = []
        for p in self.cfg.get("paths", []):
            ds = rasterio.open(base / p)
            if ds.crs is None:
                raise ValueError(f"Raster CRS missing: {p}")
            self.sources.append(ds)

    def grid(self, bounds, w, h, band=1, method=Resampling.bilinear):
        result = np.full((h, w), np.nan, dtype=np.float32)
        for ds in self.sources:
            if band > ds.count:
                raise ValueError(f"Band {band} missing in {ds.name}")
            tmp = np.full((h, w), np.nan, dtype=np.float32)
            reproject(rasterio.band(ds, band), tmp, src_nodata=ds.nodata,
                      dst_transform=from_bounds(*bounds, w, h), dst_crs=self.crs,
                      dst_nodata=np.nan, resampling=method)
            valid = np.isfinite(tmp)
            result[valid] = tmp[valid]  # later listed source wins; nodata never overwrites valid data
        return result

    def close(self):
        for ds in self.sources:
            ds.close()


def read_vectors(cfg, base, crs, aoi):
    if not cfg:
        return None
    path = base / cfg["path"]
    # Query only AOI features when supported by the driver. All geometry operations use meters.
    kwargs = {"layer": cfg["layer"]} if cfg.get("layer") else {}
    header = gpd.read_file(path, rows=0, **kwargs)
    source_crs = header.crs or cfg.get("source_crs")
    if not source_crs:
        raise ValueError(f"CRS missing for {path}; supply source_crs only if known")
    query = gpd.GeoSeries([aoi], crs=crs).to_crs(source_crs).total_bounds
    df = gpd.read_file(path, bbox=tuple(query), **kwargs)
    if df.crs is None:
        df = df.set_crs(source_crs)
    for k in ("id_field", "height_field", "width_field"):
        if cfg.get(k) and cfg[k] not in df.columns:
            raise ValueError(f"Field {cfg[k]!r} absent from {path}. Available: {list(df.columns)}")
    df = df.to_crs(crs)
    df = df[df.geometry.notna() & ~df.geometry.is_empty].copy()
    df.geometry = df.geometry.map(make_valid)
    df = df[df.intersects(aoi)].copy()
    df.geometry = df.geometry.intersection(aoi)
    return df


def build(config_path):
    config_path = Path(config_path).resolve()
    cfg = json.loads(config_path.read_text())
    base = config_path.parent
    bbox = cfg["aoi_wgs84"]
    if len(bbox) != 4 or not (-180 <= bbox[0] < bbox[2] <= 180 and -90 < bbox[1] < bbox[3] < 90):
        raise ValueError("aoi_wgs84 must be west,south,east,north in degrees")
    lon, lat = (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2
    crs = CRS.from_proj4(f"+proj=aeqd +lat_0={lat} +lon_0={lon} +datum=WGS84 +units=m +no_defs")
    aoi = gpd.GeoSeries([box(*bbox)], crs=4326).to_crs(crs).iloc[0]
    if aoi.area / 1e6 > cfg.get("max_area_km2", 25):
        raise ValueError("AOI exceeds max_area_km2; start with a small pilot")
    tile_size = number(cfg.get("tile_size_m"), 512)
    cells = int(cfg.get("terrain_cells", 32))
    pixels = int(cfg.get("texture_pixels", 256))
    if tile_size <= 0 or not 2 <= cells <= 256 or not 16 <= pixels <= 4096:
        raise ValueError("Invalid tile_size_m, terrain_cells (2..256), or texture_pixels (16..4096)")
    if cfg.get("lidar"):
        raise ValueError("Use lidar_to_rasters.py first, then configure dtm/dsm; raw LAZ is not silently ignored")
    out = (base / cfg.get("output", "web/data")).resolve()
    if out == base or base in out.parents and out.name == "input":
        raise ValueError("Output must be a dedicated generated-data directory")
    for key in ("dtm", "dsm", "canopy"):
        if cfg.get(key):
            factor(cfg[key].get("vertical_unit", "m"))
    if cfg.get('imagery') and cfg.get('naip'):
        raise ValueError('Configure imagery or naip, not both')
    imagery_cfg = cfg.get('imagery') or cfg.get('naip')
    rasters = {k: Raster(imagery_cfg if k == 'naip' else cfg.get(k), base, crs) for k in ("dtm", "dsm", "naip", "canopy")}
    staging = None
    try:
        # Terrain sampling includes an extra tile around AOI for full border tiles.
        minx, miny, maxx, maxy = aoi.bounds
        ix0, iy0 = math.floor(minx / tile_size), math.floor(miny / tile_size)
        ix1, iy1 = math.ceil(maxx / tile_size), math.ceil(maxy / tile_size)
        tile_keys = [(i, j) for i in range(ix0, ix1) for j in range(iy0, iy1)
                     if box(i*tile_size, j*tile_size, (i+1)*tile_size, (j+1)*tile_size).intersects(aoi)]
        if len(tile_keys) > cfg.get("max_tiles", 64):
            raise ValueError(f"{len(tile_keys)} tiles exceeds max_tiles")
        buildings = read_vectors(cfg.get("buildings"), base, crs, aoi)
        roads = read_vectors(cfg.get("roads"), base, crs, aoi)
        walks = read_vectors(cfg.get("sidewalks"), base, crs, aoi)
        coverage = rasters["dtm"].grid(aoi.bounds, 64, 64)
        dz = factor((cfg.get("dtm") or {}).get("vertical_unit", "m"))
        elevation_origin = float(np.nanmedian(coverage) * dz) if np.isfinite(coverage).any() else 0.0
        notes = []
        if not rasters["dtm"].sources:
            notes.append("No DTM supplied: terrain uses a flat zero elevation plane.")
        elif not np.isfinite(coverage).any():
            raise ValueError("DTM has no valid coverage inside AOI")
        counts = {"buildings": 0, "roads": 0, "sidewalks": 0, "canopy_samples": 0, "default_building_heights": 0}
        manifest = {"schema_version": 1, "name": cfg.get("name", "H-twin"),
                    "origin_wgs84": [lon, lat], "projection_wkt": crs.to_wkt(),
                    "aoi_wgs84": bbox, "elevation_origin_m": elevation_origin,
                    "vertical_datum": (cfg.get("dtm") or {}).get("vertical_datum", "unspecified"),
                    "tile_size_m": tile_size, "bounds": [minx, miny, maxx, maxy], "tiles": [], "notes": notes,
                    "counts": counts, "sources": cfg}
        out.parent.mkdir(parents=True, exist_ok=True)
        if out.exists() and not (out / "manifest.json").exists():
            raise ValueError(f"Refusing to replace {out}: not a recognized generated tile directory")
        staging = Path(tempfile.mkdtemp(prefix="houston-", dir=out.parent))
        for i, j in tile_keys:
            key = f"{i}_{j}"
            bounds = [i*tile_size, j*tile_size, (i+1)*tile_size, (j+1)*tile_size]
            boundary = box(*bounds)
            n = cells+1
            # Pixel centers coincide with terrain vertices, including shared tile edges.
            half = tile_size / cells / 2
            grid_bounds = [bounds[0]-half, bounds[1]-half, bounds[2]+half, bounds[3]+half]
            terrain = rasters["dtm"].grid(grid_bounds, n, n) * dz
            valid = np.isfinite(terrain)
            if rasters["dtm"].sources and not valid.all():
                notes.append(f"Tile {key}: {(~valid).sum()} terrain vertices missing; filled with AOI median.")
            terrain = np.where(valid, terrain-elevation_origin, 0).astype(np.float32)
            def ground(x, y):
                col = np.clip((x-bounds[0])/tile_size*cells, 0, cells)
                row = np.clip((bounds[3]-y)/tile_size*cells, 0, cells)
                c0, r0 = int(col), int(row)
                c1, r1 = min(c0+1,cells), min(r0+1,cells)
                u,v = col-c0,row-r0
                return float((1-v)*((1-u)*terrain[r0,c0]+u*terrain[r0,c1])+v*((1-u)*terrain[r1,c0]+u*terrain[r1,c1]))
            tile = {"id": key, "bounds": bounds, "terrain": {"cells": cells, "heights": terrain.ravel().tolist()},
                    "buildings": [], "roads": [], "sidewalks": [], "canopy": []}
            if buildings is not None:
                bc = cfg["buildings"]
                unit = factor(bc.get("height_unit", "m"))
                kind = bc.get("height_kind", "above_ground")
                if kind not in ("above_ground", "roof_elevation"):
                    raise ValueError("height_kind must be above_ground or roof_elevation")
                if kind == "roof_elevation" and not rasters["dtm"].sources:
                    raise ValueError("roof_elevation heights require DTM and consistent vertical datum")
                for idx in buildings.sindex.query(boundary, predicate="intersects"):
                    row = buildings.iloc[idx]
                    anchor = row.geometry.representative_point()
                    if math.floor(anchor.x/tile_size) != i or math.floor(anchor.y/tile_size) != j:
                        continue # whole footprint assigned once; no artificial walls at tile seams
                    base_z = ground(anchor.x, anchor.y)
                    height = number(row.get(bc.get("height_field")), np.nan)*unit
                    provenance = "attribute"
                    if math.isfinite(height) and kind == "roof_elevation":
                        height -= base_z + elevation_origin
                    if (not math.isfinite(height) or height <= 0) and rasters["dsm"].sources and rasters["dtm"].sources:
                        from rasterio.features import geometry_mask
                        bb = row.geometry.bounds
                        dsm = rasters["dsm"].grid(bb, 16, 16)*factor(cfg["dsm"].get("vertical_unit", "m"))
                        dtm = rasters["dtm"].grid(bb, 16, 16)*dz
                        mask = geometry_mask([mapping(row.geometry)], (16,16), from_bounds(*bb,16,16), invert=True)
                        values = (dsm-dtm)[mask & np.isfinite(dsm) & np.isfinite(dtm)]
                        height = float(np.percentile(values,90)) if len(values) else np.nan
                        provenance = "DSM-DTM_p90"
                    if not math.isfinite(height) or height <= 0:
                        height = float(bc.get("default_height_m",8))
                        provenance = "default"
                        counts["default_building_heights"] += 1
                    if height <= 0:
                        raise ValueError("default_height_m must be positive")
                    tile["buildings"].append({"id": str(row.get(bc.get("id_field"),row.name)),
                          "geometry": mapping(row.geometry), "base_m": base_z, "height_m": height,
                          "height_source": provenance, "footprint_source": bc.get("footprint_source","configured")})
                    counts["buildings"] += 1
            for name, df in (("roads",roads),("sidewalks",walks)):
                if df is None:
                    continue
                vc = cfg[name]
                for idx in df.sindex.query(boundary,predicate="intersects"):
                    row = df.iloc[idx]
                    width = number(row.get(vc.get("width_field")), np.nan)*factor(vc.get("width_unit","m"))
                    if not math.isfinite(width) or width <= 0:
                        width = float(vc.get("default_width_m",10 if name=="roads" else 1.8))
                    if width <= 0:
                        raise ValueError("Surface widths must be positive")
                    geom = row.geometry
                    surface = geom if parts(geom,"Polygon") else geom.buffer(width/2)
                    clipped = surface.intersection(boundary)
                    for poly in parts(clipped,"Polygon"):
                        tile[name].append({"geometry": mapping(poly), "width_m":width})
                        counts[name] += 1
            if rasters["canopy"].sources:
                cc = cfg["canopy"]
                spacing = float(cc.get("sample_spacing_m",20))
                if spacing < 2:
                    raise ValueError("Canopy sample_spacing_m must be at least 2")
                cn = max(1,math.ceil(tile_size/spacing))
                canopy = rasters["canopy"].grid(bounds,cn,cn)*factor(cc.get("vertical_unit","m"))
                for r,c in np.argwhere(np.isfinite(canopy)&(canopy>=cc.get("minimum_height_m",2))):
                    x,y = bounds[0]+(c+.5)*tile_size/cn,bounds[3]-(r+.5)*tile_size/cn
                    from shapely.geometry import Point
                    if not aoi.covers(Point(x,y)):
                        continue
                    tile["canopy"].append([x,y,ground(x,y),float(canopy[r,c]),tile_size/cn*.4])
                counts["canopy_samples"] += len(tile["canopy"])
            if rasters["naip"].sources:
                nc = imagery_cfg
                bands = nc.get("rgb_bands",[1,2,3])
                if len(bands)!=3:
                    raise ValueError("Imagery rgb_bands requires three band numbers")
                rgb = np.stack([rasters["naip"].grid(bounds,pixels,pixels,b) for b in bands],axis=-1)
                lo,hi = nc.get("value_range",[0,255])
                if hi<=lo:
                    raise ValueError("Invalid imagery value_range")
                alpha = np.isfinite(rgb).all(axis=-1)*255
                rgba = np.dstack([np.nan_to_num(np.clip((rgb-lo)/(hi-lo)*255,0,255)).astype(np.uint8),alpha.astype(np.uint8)])
                Image.fromarray(rgba).save(staging/f"{key}.png")
                tile["texture"] = f"{key}.png"
            (staging/f"{key}.json").write_text(json.dumps(tile,allow_nan=False,separators=(",",":")))
            manifest["tiles"].append({"id":key,"bounds":bounds,"file":f"{key}.json","building_count":len(tile["buildings"])})
            print(f"Compiled {key}: {len(tile['buildings'])} buildings")
        (staging/"manifest.json").write_text(json.dumps(manifest,indent=2,allow_nan=False))
        # Only replace a previously recognized generated output after full successful compilation.
        backup = None
        if out.exists():
            backup = Path(tempfile.mkdtemp(prefix="houston-old-", dir=out.parent))
            backup.rmdir()
            out.rename(backup)
        try:
            staging.rename(out)
        except Exception:
            if backup:
                backup.rename(out)
            raise
        if backup:
            shutil.rmtree(backup)
        print(f"Saved {len(tile_keys)} tiles to {out}\n{counts}")
        return manifest
    finally:
        for raster in rasters.values():
            raster.close()
        if staging and staging.exists():
            shutil.rmtree(staging)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("config", help="JSON configuration, paths relative to this file")
    build(parser.parse_args().config)
