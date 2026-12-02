"""Probe LAZ readers before streaming, preferring LASzip for Point14-v4 support."""
from pathlib import Path
import laspy


def open_lidar(path):
    # LAS files need no decompression backend. Probe compressed files so errors
    # that lazrs raises only on its first read are handled here, before outputs.
    available = laspy.LazBackend.detect_available()
    preferred = [laspy.LazBackend.Laszip, laspy.LazBackend.LazrsParallel, laspy.LazBackend.Lazrs]
    candidates = [backend for backend in preferred if backend in available]
    with laspy.open(path) as metadata:
        compressed = metadata.header.are_points_compressed
    if not compressed:
        return laspy.open(path)
    errors = []
    for backend in candidates:
        reader = None
        try:
            reader = laspy.open(path, laz_backend=backend)
            if reader.header.point_count:
                reader.read_points(1)
                reader.seek(0)
            print(f'LiDAR reader: {backend.name} ({Path(path).name})', flush=True)
            return reader
        except Exception as exc:
            if reader is not None:
                reader.close()
            errors.append(f'{backend.name}: {exc}')
    details = '\n'.join(errors) or 'No decompression backend is installed.'
    raise RuntimeError(
        'No installed reader could decode this LAZ file. LASzip supports the Point14-v4 '
        'compression that lazrs may reject. Install LASzip in the project environment:\n'
        r'.\.venv\Scripts\python.exe -m pip install -U "laspy[laszip,lazrs]"' + '\n' + details
    )


def read_lidar(path):
    with open_lidar(path) as reader:
        return reader.read()
