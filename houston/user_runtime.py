"""Run shared source code in a private per-user runtime; never reuse the shared venv."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time


def clean_env():
    return {k:v for k,v in os.environ.items() if k.upper() not in ('PYTHONHOME','PYTHONPATH')}


def atomic_copy(source, target):
    target.parent.mkdir(parents=True,exist_ok=True)
    if target.exists() and source.stat().st_size==target.stat().st_size and hashlib.sha256(source.read_bytes()).digest()==hashlib.sha256(target.read_bytes()).digest():return
    temporary=target.with_name(target.name+'.sync-tmp')
    shutil.copy2(source,temporary);os.replace(temporary,target)


def sync_sources(project, runtime):
    source=project/'houston';dest=runtime/'houston'
    for path in source.iterdir():
        if path.is_file() and (path.suffix in ('.py','.md') or path.name=='requirements.txt'):
            atomic_copy(path,dest/path.name)
    for path in (source/'web').rglob('*'):
        relative=path.relative_to(source/'web')
        if not path.is_file() or 'data'==relative.parts[0] or path.suffix=='.bak' or path.name.endswith('.sync-tmp'):continue
        atomic_copy(path,dest/'web'/relative)
    settings=dest/'app_settings.json'
    if not settings.exists():
        original=source/'app_settings.json'
        cfg=json.loads(original.read_text(encoding='utf-8')) if original.exists() else {}
        # Relative GIS paths refer to the shared project, not the private runtime.
        for key in ('tile_index','lidar_folder','imagery','buildings','sidewalks','roads'):
            value=cfg.get(key)
            if isinstance(value,str) and value and '\n' not in value and not Path(value).is_absolute():
                cfg[key]=str((project/value).resolve())
        # Another user's optional model environment is not reusable automatically.
        cfg.update(segmentation_enabled=False,segmentation_python='')
        settings.write_text(json.dumps(cfg,indent=2),encoding='utf-8')
    cache=source/'hgac_input/sid_extent_index.json'
    if cache.exists() and not (dest/'hgac_input/sid_extent_index.json').exists():
        atomic_copy(cache,dest/'hgac_input/sid_extent_index.json')
    return dest


@contextmanager
def runtime_lock(runtime):
    runtime.mkdir(parents=True,exist_ok=True)
    with (runtime/'user_runtime.lock').open('a+b') as file:
        file.seek(0);file.write(b'0');file.flush();file.seek(0)
        try:
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(file.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(file,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as exc:raise RuntimeError('This user already has this project running. Close that dashboard first.') from exc
        try:yield
        finally:
            if os.name=='nt':
                file.seek(0);msvcrt.locking(file.fileno(),msvcrt.LK_UNLCK,1)
            else:fcntl.flock(file,fcntl.LOCK_UN)


def choose_port(preferred):
    for port in range(preferred,min(preferred+50,65536)):
        with socket.socket() as sock:
            try:sock.bind(('127.0.0.1',port));return port
            except OSError:pass
    raise RuntimeError('No free dashboard port; choose another -Port value.')


def ensure_environment(runtime, base_python, rebuild=False, overture=False):
    envdir=runtime/'.venv';exe=envdir/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
    if rebuild and envdir.exists():envdir.rename(runtime/('.venv_backup_'+str(time.time_ns())))
    if not exe.exists():
        print('Creating your own Python environment. First setup may take several minutes.',flush=True)
        subprocess.run([base_python,'-E','-m','venv',str(envdir)],check=True,env=clean_env())
    probe=subprocess.run([str(exe),'-E','-c','import sys; print(sys.version)'],env=clean_env(),capture_output=True,text=True)
    if probe.returncode:raise RuntimeError('Private environment cannot start. Run the launcher with --rebuild-environment.')
    requirements=runtime/'houston/requirements.txt'
    digest=hashlib.sha256(requirements.read_bytes()+b'per-user-v1').hexdigest()
    marker=runtime/'installed_requirements.sha256'
    if not marker.exists() or marker.read_text()!=digest:
        subprocess.run([str(exe),'-E','-m','pip','install','-r',str(requirements)],check=True,env=clean_env())
        subprocess.run([str(exe),'-E','-c','import geopandas,rasterio,laspy,laszip'],check=True,env=clean_env())
        marker.write_text(digest)
    if overture:
        subprocess.run([str(exe),'-E','-m','pip','install','overturemaps'],check=True,env=clean_env())
    return exe


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project',required=True);parser.add_argument('--base-python',default=sys.executable)
    parser.add_argument('--runtime', type=Path, help='Reuse an existing private runtime directory in place.')
    parser.add_argument('--port',type=int,default=5220);parser.add_argument('--rebuild-environment',action='store_true')
    parser.add_argument('--install-overture',action='store_true');args=parser.parse_args()
    project=Path(args.project).resolve()
    if not (project/'houston/app_server.py').is_file():raise ValueError('Select the existing H-twin project folder.')
    if not (project/'houston/web/vendor/three/three.module.js').is_file():raise ValueError('Bundled viewer assets are missing from the shared project.')
    if not 1024<=args.port<=65535:raise ValueError('Port must be 1024..65535')
    appdata=os.environ.get('LOCALAPPDATA')
    if not appdata:raise RuntimeError('LOCALAPPDATA missing. Run under your Windows user account.')
    identity=hashlib.sha256(os.path.normcase(str(project)).encode()).hexdigest()[:12]
    runtime=Path(appdata)/'HGAC/H-twin'/identity
    if args.runtime is not None:
        runtime = args.runtime.resolve()
        if runtime == project or not (runtime / 'houston/app_settings.json').is_file():
            parser.error('--runtime must point to an existing private runtime with houston/app_settings.json.')
    with runtime_lock(runtime):
        sync_sources(project,runtime)
        exe=ensure_environment(runtime,args.base_python,args.rebuild_environment,args.install_overture)
        print('Shared source project:',project,flush=True)
        print('Your private runtime and outputs:',runtime,flush=True)
        print('Your Python:',exe,flush=True)
        print('Verify data paths and ArcGIS licensing under your own account.',flush=True)
        port=choose_port(args.port)
        print(f'Opening http://localhost:{port}',flush=True)
        return subprocess.call([str(exe),'-E','-X','utf8',str(runtime/'houston/app_server.py'),
                               '--port',str(port)],cwd=runtime,env=clean_env())


if __name__=='__main__':
    try:sys.exit(main())
    except KeyboardInterrupt:sys.exit(130)
    except Exception as exc:print('Startup failed:',exc,file=sys.stderr);sys.exit(1)
