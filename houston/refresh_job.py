"""Recompute analyses from a completed job's saved crop, without ArcGIS or tile search."""
import json
import os
from pathlib import Path
import shutil
import tempfile
import zipfile
from analyze_scene import analyze


def link_or_copy(source,target):
    target=Path(target)
    target.parent.mkdir(parents=True,exist_ok=True)
    try:os.link(source,target)
    except OSError:shutil.copy2(source,target)
    return str(target)


def refresh(folder):
    folder=Path(folder);downloads=folder/'downloads'
    settings=json.loads((folder/'settings.json').read_text())
    with tempfile.TemporaryDirectory(prefix='analysis_',dir=folder) as temporary:
        root=Path(temporary);work=root/'pilot_output';inputs=root/'hgac_input';inputs.mkdir()
        link_or_copy(folder/'live/crop.laz',work/'crop_30m.laz')
        link_or_copy(downloads/'report.json',work/'report.json')
        for name in ('dtm.tif','dsm.tif','surface_height.tif'):link_or_copy(downloads/name,work/'rasters'/name)
        shutil.copytree(folder/'web/data',root/'web/data',copy_function=link_or_copy)
        config={}
        for layer in ('roads','sidewalks','buildings'):
            source=downloads/(layer+'.geojson')
            config[layer]={'path':str(source),'default_width_m':settings.get(layer[:-1]+'_width_m',10 if layer=='roads' else .6096)} if source.exists() else None
        (inputs/'config.json').write_text(json.dumps(config))
        summary=analyze(root,settings)
        for file in (root/'analysis_output').iterdir():
            target=downloads/file.name;temp=downloads/(file.name+'.part');shutil.copy2(file,temp);temp.replace(target)
    archive_temp=downloads/'results.zip.part'
    with zipfile.ZipFile(archive_temp,'w',zipfile.ZIP_DEFLATED) as archive:
        for file in sorted(downloads.iterdir()):
            if file.is_file() and file.name!='results.zip' and not file.name.endswith('.part'):archive.write(file,file.name)
    archive_temp.replace(downloads/'results.zip')
    return summary
