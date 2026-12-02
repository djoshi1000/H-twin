"""Local browser AOI processing service. ArcGIS Pro remains the SID/GIS engine."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import uuid
import webbrowser
import zipfile
from http.server import ThreadingHTTPServer
from urllib.parse import urlsplit,unquote
from flood_scene import handle_request
from serve import Handler as ViewerHandler
from aoi_pipeline import DEFAULTS,validate_aoi,clean_env
from tile_overlay import tile_features
from lidar_checkpoint import CHECKPOINT, RASTER_REPORT
from pyproj import Transformer

ROOT=Path(__file__).resolve().parent
JOBS=ROOT/'app_jobs'
LOCK=threading.Lock()
STATE_LOCK=threading.Lock()
SETTINGS=dict(DEFAULTS)
CHILD=None


def state_write(folder,state):
    with STATE_LOCK:
        temp=folder/'state.tmp';temp.write_text(json.dumps(state,indent=2));temp.replace(folder/'state.json')


def process(folder,settings,retry_from=None):
    global CHILD
    state={'id':folder.name,'status':'running','message':'Selecting LiDAR tiles','log':[]}
    state_write(folder,state)
    try:
        cmd=[sys.executable,'-E','-X','utf8',str(ROOT/'aoi_pipeline.py'),'--aoi',str(folder/'aoi.geojson'),'--settings',str(folder/'settings.json')]
        if retry_from is not None:
            cmd.extend(['--retry-from',str(retry_from)])
        with (folder/'process.log').open('w',encoding='utf-8') as log:
            child=subprocess.Popen(cmd,start_new_session=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding='utf-8',errors='replace',env=clean_env(),cwd=ROOT.parent)
            CHILD=child
            for line in child.stdout:
                line=line.rstrip();log.write(line+'\n');log.flush();state['log']=(state['log']+[line])[-30:];state['message']=line
                state_write(folder,state)
            code=child.wait()
        if code:
            for line in reversed(state['log']):
                if line.startswith(('GIS path preflight:','FileNotFoundError:')):
                    raise RuntimeError(line.split(': ',1)[-1])
            raise RuntimeError(f'Processing exited with code {code}; see process.log and log below.')
        print('Saving immutable job outputs',flush=True)
        shutil.copytree(ROOT/'web/data',folder/'web/data')
        downloads=folder/'downloads';downloads.mkdir()
        for file in (ROOT/'analysis_output').iterdir():
            if file.is_file():shutil.copy2(file,downloads/file.name)
        for relative in ('report.json','rasters/dtm.tif','rasters/dsm.tif','rasters/surface_height.tif',RASTER_REPORT):
            file=ROOT/'pilot_output'/relative;shutil.copy2(file,downloads/file.name)
        for name in ('buildings.geojson','sidewalks.geojson','roads.geojson','selected_sid_files.txt','selection_report.json','building_source_report.json'):
            file=ROOT/'hgac_input'/name
            # Config is authoritative: avoid stale GeoJSON files for omitted layers.
            cfg=json.loads((ROOT/'hgac_input/config.json').read_text())
            if name.endswith('.geojson') and not cfg.get(name.split('.')[0]):continue
            if file.exists():shutil.copy2(file,downloads/name)
        if settings.get('public_layers') or settings.get('segmentation_enabled'):
            context=json.loads((ROOT/'public_context_output/public_context_report.json').read_text())
            for name in ['public_context_report.json']+[layer['file'] for layer in context['layers']]:
                shutil.copy2(ROOT/'public_context_output'/name,downloads/name)
        if settings.get('segmentation_enabled'):
            for file in (ROOT/'segmentation_output').iterdir():
                if file.is_file() and file.suffix in ('.tif','.json','.geojson'):shutil.copy2(file,downloads/file.name)
        shutil.copy2(folder/'process.log',downloads/'process.log')
        with zipfile.ZipFile(downloads/'results.zip','w',zipfile.ZIP_DEFLATED) as archive:
            for file in sorted(downloads.iterdir()):
                if file.name!='results.zip':archive.write(file,file.name)
        summary=json.loads((downloads/'summary.json').read_text())
        shutil.copy2(ROOT/'pilot_output'/CHECKPOINT, folder/CHECKPOINT)
        from classic_live import snapshot
        snapshot(ROOT,folder)
        state.update(status='complete',message='Scene and analysis ready',
          summary=summary,
          downloads=[f.name for f in sorted(downloads.iterdir())],viewer=f'/jobs/{folder.name}/viewer/index.html')
    except Exception as exc:
        state.update(status='failed',message=str(exc))
    finally:
        CHILD=None;state_write(folder,state);LOCK.release()


def refresh_process(folder,state):
    try:
        from refresh_job import refresh
        state.update(status='running',message='Updating analyses from saved cropped LiDAR',log=[]);state_write(folder,state)
        summary=refresh(folder)
        state.update(status='complete',message='Updated analyses ready',summary=summary,
          downloads=[f.name for f in sorted((folder/'downloads').iterdir()) if not f.name.endswith('.part')])
    except Exception as exc:
        state.update(status='complete',message='Analysis update failed; saved result retained: '+str(exc))
    finally:state_write(folder,state);LOCK.release()


class Handler(ViewerHandler):
    def json_response(self,value,status=200):
        body=json.dumps(value,allow_nan=False).encode();self.send_response(status)
        self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(body)))
        self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(body)

    def do_GET(self):
        path=urlsplit(self.path).path
        if handle_request(self, path, JOBS, 'GET'):
            return
        import re
        match=re.fullmatch(r'/jobs/([0-9a-f]{32})/viewer/data/(-?\d+_-?\d+)\.points\.bin',path)
        if match:
            from classic_live import serve_tile
            return serve_tile(self,JOBS/match[1],match[2])
        if path=='/api/config':return self.json_response(SETTINGS)
        if path=='/api/public-sources':
            from public_context import catalog
            return self.json_response(catalog())
        if path.startswith('/api/jobs/') and path.endswith('/profiles'):
            identity=path.split('/')[3]
            if not valid_id(identity):return self.json_response({'error':'Invalid job ID'},404)
            try:
                rows=json.loads((JOBS/identity/'downloads/profile_samples.json').read_text())
                manifest=json.loads((JOBS/identity/'web/data/manifest.json').read_text())
                project=Transformer.from_crs(4326,manifest['projection_wkt'],always_xy=True)
                for row in rows:
                    x,y=project.transform(row['longitude'],row['latitude'])
                    elevation=row['elevation_m']
                    row.update(world_x_m=x,world_y_m=y,world_z_m=float(elevation)-manifest['elevation_origin_m'] if elevation not in ('',None) else None)
                return self.json_response(rows)
            except (OSError,ValueError,KeyError) as exc:return self.json_response({'error':str(exc)},404)
        if path=='/api/jobs/latest':
            candidates = [
                state_file.parent for state_file in JOBS.glob('*/state.json')
                if valid_id(state_file.parent.name) and (state_file.parent / 'aoi.geojson').is_file()
                and (state_file.parent / 'settings.json').is_file()
            ]
            newest = max(candidates, key=lambda folder: (folder / 'settings.json').stat().st_mtime_ns, default=None)
            return self.json_response({'id':newest.name if newest else None})
        if path.startswith('/api/jobs/'):

            identity=path.removeprefix('/api/jobs/')
            if not valid_id(identity):return self.json_response({'error':'Invalid job ID'},404)
            file=JOBS/identity/'state.json'
            if not file.is_file():return self.json_response({'error':'Job not found'},404)
            with STATE_LOCK:state=json.loads(file.read_text())
            return self.json_response(state)
        return super().do_GET()

    def do_POST(self):
        endpoint=urlsplit(self.path).path
        if handle_request(self, endpoint, JOBS, 'POST'):
            return
        refresh_endpoint=endpoint.startswith('/api/jobs/') and endpoint.endswith('/analyze')
        retry_endpoint=endpoint.startswith('/api/jobs/') and endpoint.endswith('/retry')
        if endpoint not in ('/api/jobs','/api/tiles') and not (refresh_endpoint or retry_endpoint):return self.json_response({'error':'Unknown endpoint'},404)
        origin=self.headers.get('Origin')
        expected={f'http://127.0.0.1:{self.server.server_port}',f'http://localhost:{self.server.server_port}'}
        if origin and origin not in expected:return self.json_response({'error':'Foreign origin rejected'},403)
        if self.headers.get('Content-Type','').split(';')[0]!='application/json':return self.json_response({'error':'JSON required'},415)
        if refresh_endpoint:
            identity=endpoint.split('/')[3]
            if not valid_id(identity):return self.json_response({'error':'Invalid job ID'},404)
            folder=JOBS/identity
            try:state=json.loads((folder/'state.json').read_text())
            except OSError:return self.json_response({'error':'Job not found'},404)
            if state['status']!='complete':return self.json_response({'error':'A completed result is required'},409)
            if not LOCK.acquire(blocking=False):return self.json_response({'error':'A job is running'},409)
            state.update(status='queued',message='Starting analysis update');state_write(folder,state)
            threading.Thread(target=refresh_process,args=(folder,state),daemon=True).start()
            return self.json_response({'id':identity},202)
        if endpoint=='/api/tiles':
            try:
                length=int(self.headers.get('Content-Length','0'))
                if not 0<length<=100_000:raise ValueError('Invalid request length')
                request=json.loads(self.rfile.read(length))
                result=tile_features(request.get('tile_index') or SETTINGS['tile_index'],request['bounds'],SETTINGS.get('tile_name_field','Name'))
                return self.json_response(result)
            except (ValueError,KeyError,TypeError,OSError) as exc:return self.json_response({'error':str(exc)},400)
            except Exception as exc:return self.json_response({'error':str(exc)},500)
        if not LOCK.acquire(blocking=False):return self.json_response({'error':'A job is running. Wait for it to finish.'},409)
        try:
            length=int(self.headers.get('Content-Length','0'))
            if not 0<length<=100_000:raise ValueError('Request must be 1..100000 bytes')
            request=json.loads(self.rfile.read(length));settings=dict(SETTINGS)
            retry_from=None
            if retry_endpoint:
                identity=endpoint.split('/')[3]
                if not valid_id(identity):
                    raise ValueError('Invalid job ID')
                retry_from=JOBS/identity
                state_file=retry_from/'state.json'
                if not (state_file.is_file() and (retry_from/'aoi.geojson').is_file()):
                    raise ValueError('Saved selection not found.')
                if json.loads(state_file.read_text())['status'] not in ('failed','complete'):
                    raise ValueError('Wait for the saved job to finish.')
                request['aoi']=json.loads((retry_from/'aoi.geojson').read_text())
                settings.update(json.loads((retry_from/'settings.json').read_text()))
            editable={'tile_index','lidar_folder','pro_python','imagery','buildings','sidewalks','roads','vertical_unit','resolution',
              'refresh_sid_index','refresh_lidar_index','profile_spacing_m','max_points','public_layers','refresh_public_context',
              'display_max_points','building_source','height_field','height_unit','height_kind','segmentation_enabled','segmentation_python','segmentation_classes','layer_symbols'}
            supplied=request.get('settings',{})
            if not isinstance(supplied,dict) or set(supplied)-editable:raise ValueError('Unsupported settings')
            settings.update(supplied)
            if settings.get('building_source') not in ('hgac_first','hgac_only','overture_only'):raise ValueError('Unknown building source')
            if settings.get('height_unit') not in ('m','ft','us_survey_ft'):raise ValueError('Unknown building height unit')
            if settings.get('height_kind') not in ('above_ground','roof_elevation'):raise ValueError('Unknown height meaning')
            if not isinstance(settings.get('segmentation_enabled'),bool):raise ValueError('Segmentation enabled must be true/false')
            symbols=settings.get('layer_symbols',{})
            if not isinstance(symbols,dict) or any(v not in ('circle','bus','tree','rail','water','park','building') for v in symbols.values()):raise ValueError('Unknown map symbol')
            from public_context import SOURCES
            layers=settings.get('public_layers',[])
            if not isinstance(layers,list) or any(not isinstance(k,str) or k not in SOURCES for k in layers):raise ValueError('Unknown public context layer')
            if not isinstance(settings.get('refresh_public_context',False),bool):raise ValueError('Public refresh must be true/false')
            if settings['vertical_unit'] not in ('m','ft','us_survey_ft'):raise ValueError('Unknown vertical unit')
            settings['max_points']=int(settings['max_points'])
            if settings['max_points']!=0 and not 100_000<=settings['max_points']<=50_000_000:raise ValueError('Point limit must be 0 (all), or 100000..50000000')
            settings['display_max_points']=int(settings.get('display_max_points',0))
            if settings['display_max_points']<0:raise ValueError('Display limit must be zero or positive')
            # Small tolerance for the map projection scale of a nominal 1 km² indexed tile.
            if not retry_endpoint and request.get('selection_mode')=='tile':
                count=len(request['aoi'].get('features',[])) if request['aoi'].get('type')=='FeatureCollection' else 1
                if not 1<=count<=4:raise ValueError('Select between one and four tiles')
                settings['max_area_km2']=float(settings['max_area_km2'])*1.05*count
            validate_aoi(request['aoi'],float(settings['max_area_km2']))
            folder=JOBS/uuid.uuid4().hex;folder.mkdir(parents=True)
            (folder/'aoi.geojson').write_text(json.dumps(request['aoi']))
            (folder/'settings.json').write_text(json.dumps(settings,indent=2))
            if retry_from is not None:
                original = retry_from / 'retry_origin.txt'
                origin = original.read_text(encoding='ascii') if original.is_file() else retry_from.name
                (folder/'retry_origin.txt').write_text(origin,encoding='ascii')
            state_write(folder,{'id':folder.name,'status':'queued','message':'Starting','log':[]})
            thread=threading.Thread(target=process,args=(folder,settings,retry_from),daemon=True);thread.start()
            return self.json_response({'id':folder.name},202)
        except (ValueError,KeyError,TypeError) as exc:
            LOCK.release();return self.json_response({'error':str(exc)},400)
        except Exception as exc:
            LOCK.release();return self.json_response({'error':str(exc)},500)

    def translate_path(self,path):
        path=unquote(urlsplit(path).path)
        if path=='/':return str(ROOT/'web/app.html')
        if path.startswith('/jobs/'):
            parts=path.strip('/').split('/')
            if len(parts)<4 or not valid_id(parts[1]):return str(ROOT/'web/__missing__')
            identity=parts[1];rest=parts[3:]
            if '..' in rest or any('\\' in p for p in rest):return str(ROOT/'web/__missing__')
            if parts[2]=='viewer':
                if rest[0]=='data':base=JOBS/identity/'web/data';rest=rest[1:]
                elif len(rest)==1 and rest[0] in ('index.html','viewer.js','style.css'):base=ROOT/'web'
                else:return str(ROOT/'web/__missing__')
            elif parts[2]=='downloads':base=JOBS/identity/'downloads'
            else:return str(ROOT/'web/__missing__')
            target=base.joinpath(*rest).resolve()
            return str(target) if target.is_relative_to(base.resolve()) else str(ROOT/'web/__missing__')
        return super().translate_path(path)


def valid_id(value):
    return len(value)==32 and all(c in '0123456789abcdef' for c in value)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--port',type=int,default=5219);p.add_argument('--settings',default=str(ROOT/'app_settings.json'));p.add_argument('--no-browser',action='store_true')
    args=p.parse_args();file=Path(args.settings)
    if file.exists():SETTINGS.update(json.loads(file.read_text()))
    else:file.write_text(json.dumps(SETTINGS,indent=2))
    if SETTINGS.get('tile_index_sources'):
        from prepare_tile_catalog import build_catalog
        merged=build_catalog(SETTINGS['tile_index_sources'],ROOT/'tile_catalog')
        SETTINGS['tile_index']=str(merged.resolve());file.write_text(json.dumps(SETTINGS,indent=2))
    JOBS.mkdir(exist_ok=True)
    for old in JOBS.glob('*/state.json'):
        state=json.loads(old.read_text())
        if state.get('status') in ('queued','running'):
            state.update(status='failed',message='Previous processing was interrupted. Use Retry saved area.');state_write(old.parent,state)
    server=ThreadingHTTPServer(('127.0.0.1',args.port),Handler)
    print(f'H-twin: http://127.0.0.1:{args.port}',flush=True)
    if not args.no_browser:threading.Timer(.5,lambda:webbrowser.open(f'http://127.0.0.1:{args.port}')).start()
    try:server.serve_forever()
    except KeyboardInterrupt:
        if CHILD and CHILD.poll() is None:
            if os.name=='nt':subprocess.run(['taskkill','/PID',str(CHILD.pid),'/T','/F'],check=False)
            else:
                import signal
                os.killpg(CHILD.pid,signal.SIGTERM)
    finally:server.server_close()
