"""Local-only server. Serves the viewer and Three.js; does not expose raw GIS inputs."""
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
from urllib.parse import unquote, urlsplit
import argparse

ROOT = Path(__file__).resolve().parent

class Handler(SimpleHTTPRequestHandler):
    def translate_path(self, path):
        url = unquote(urlsplit(path).path)
        if url.startswith('/node_modules/three/'):
            root = ROOT.parent / 'node_modules' / 'three'
            relative = url.removeprefix('/node_modules/three/')
        else:
            root, relative = ROOT / 'web', url.lstrip('/')
        target = (root / relative).resolve()
        if not target.is_relative_to(root.resolve()):
            return str(ROOT / 'web' / '__forbidden__')
        return str(target)

if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--port',type=int,default=5219)
    args=parser.parse_args()
    print(f'H-twin: http://127.0.0.1:{args.port}',flush=True)
    ThreadingHTTPServer(('127.0.0.1',args.port),Handler).serve_forever()
