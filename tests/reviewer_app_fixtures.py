from hashlib import sha256
import importlib.util
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[1]
APP_PATH = 'scripts/reviewer_app.py'


def load_freshness_app(destination, paths):
    source = subprocess.check_output(
        ['git', '-C', str(ROOT), 'cat-file', 'blob', '878f6a3a6e84af9c2959075037bef8c5cd9ae2a8'], timeout=10)
    if sha256(source).hexdigest() != 'fab5b4b7862997baf237b4671d84ab497f800a5f88afb7d4e8dd48f8c674a1e3':
        raise ValueError('freshness App fixture source differs')
    for relpath in paths:
        path = destination / relpath
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(source if relpath == APP_PATH else (ROOT / relpath).read_bytes())
    spec = importlib.util.spec_from_file_location('freshness_app_fixture', destination / APP_PATH)
    app = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(app)
    return app
