"""Compile prepared H-GAC GIS layers and restore the existing small LiDAR point layer."""
import argparse
import json
from pathlib import Path
from compiler import build


if __name__=='__main__':
    root=Path(__file__).resolve().parent
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config',default=str(root/'hgac_input'/'config.json'))
    p.add_argument('--display-max-points',type=int,default=0,help='0 displays all retained points')
    p.add_argument('--pilot-report',default=str(root/'pilot_output'/'report.json'))
    a=p.parse_args();config_path=Path(a.config).resolve();report_path=Path(a.pilot_report).resolve()
    config=json.loads(config_path.read_text());report=json.loads(report_path.read_text())
    if config['aoi_wgs84']!=report['aoi_wgs84']:
        raise ValueError('Prepared GIS AOI differs from current LiDAR pilot; rerun prepare_hgac_inputs.py')
    crop=report_path.parent/'crop_30m.laz'
    if not crop.exists():raise FileNotFoundError(crop)
    imagery=config.get('imagery') or config.get('naip')
    if not imagery:raise ValueError('Prepared aerial imagery missing; rerun prepare_hgac_inputs.py')
    from classic_live import prepare
    build(config_path)
    prepare(crop,report,(config_path.parent/config['output']).resolve(),a.display_max_points,imagery,config_path.parent)
    print('H-GAC scene complete. Run python houston/serve.py')
