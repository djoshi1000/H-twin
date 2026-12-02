"""Persistent LAS/LAZ path catalog keyed by source folder AND normalized tile name."""
import json
from pathlib import Path
import re


def tile_key(value):
    stem=Path(str(value).strip().replace('\\','/')).stem.lower()
    matches=re.findall(r'(?<![A-Za-z0-9])\d{2}[A-Za-z]{3}\d{6}(?![A-Za-z0-9])',stem)
    return matches[0].lower() if matches else stem


def file_locations(roots,cache_file,refresh=False):
    cache_file=Path(cache_file)
    try:cache=json.loads(cache_file.read_text())
    except (OSError,ValueError):cache={}
    folders=cache.get('folders',{});changed=False
    for root in dict.fromkeys(str(Path(r).resolve()) for r in roots):
        if not refresh and root in folders:continue
        files={};folder=Path(root)
        print(f'Caching LiDAR file paths: {folder} (no point decompression)',flush=True)
        if folder.is_dir():
            for file in folder.rglob('*'):
                if file.is_file() and file.suffix.lower() in ('.las','.laz'):
                    files.setdefault(tile_key(file.name),[]).append(str(file.resolve()))
        folders[root]={'available':folder.is_dir(),'files':files};changed=True
        print(f'Cached {sum(map(len,files.values())):,} point-cloud paths',flush=True)
    if changed:
        cache_file.parent.mkdir(parents=True,exist_ok=True)
        temporary=cache_file.with_suffix('.tmp');temporary.write_text(json.dumps({'version':1,'folders':folders},indent=2));temporary.replace(cache_file)
    return folders
