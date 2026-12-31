"""Download the SCRFD and ArcFace models once. The station itself works without internet.

They come from InsightFace's official release and are offered for non-commercial research only:
https://github.com/deepinsight/insightface#license
"""
import hashlib
import io
from pathlib import Path
import sys
import urllib.request
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import config  # noqa: E402
from src.face_model import DETECTOR, RECOGNISER  # noqa: E402

URL = 'https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_sc.zip'
SHA256 = '57d31b56b6ffa911c8a73cfc1707c73cab76efe7f13b675a05223bf42de47c72'


def correct(data, expected):
    return hashlib.sha256(data).hexdigest() == expected


def main():
    wanted = dict((DETECTOR, RECOGNISER))
    config.MODELS_DIR.mkdir(parents=True, exist_ok=True)
    if all((config.MODELS_DIR / name).is_file() and correct((config.MODELS_DIR / name).read_bytes(), digest) for name, digest in wanted.items()):
        print('[OK] The models are already here.')
        return 0
    print('Downloading 15 MB from', URL)
    with urllib.request.urlopen(URL, timeout=60) as response:
        data = response.read(20 * 1024 * 1024)
    if not correct(data, SHA256):
        print('[ERROR] The download is not the expected file. Nothing was saved.', file=sys.stderr)
        return 1
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for entry in archive.namelist():
            name = entry.rsplit('/', 1)[-1]
            if name in wanted:
                content = archive.read(entry)
                if not correct(content, wanted[name]):
                    print(f'[ERROR] {name} is not the expected model.', file=sys.stderr)
                    return 1
                partial = config.MODELS_DIR / (name + '.partial')
                partial.write_bytes(content)
                partial.replace(config.MODELS_DIR / name)
    print('[OK] Models saved in', config.MODELS_DIR)
    return 0


if __name__ == '__main__':
    sys.exit(main())
