"""Development/Windows source metadata agrees; do not inspect existing releases."""
import json
from pathlib import Path
import re


def test_current_source_version_and_lock_metadata_agree():
    root = Path(__file__).resolve().parents[1]
    backend = re.search(r'^APP_VERSION = "([^"]+)"', (root / 'src/runtime.py').read_text(encoding='utf-8'), re.M)[1]
    frontend = re.search(r"APP_VERSION = 'v([^']+)'", (root / 'frontend/src/lib/appInfo.ts').read_text(encoding='utf-8'))[1]
    assert backend == frontend
    assert re.fullmatch(r'\d+\.\d+\.\d+(?:\.\d+)?', backend)
    parts = backend.split('.')
    metadata = '.'.join(parts[:3]) + ('-hotfix.' + parts[3] if len(parts) == 4 else '')
    for folder in (root, root / 'frontend'):
        package = json.loads((folder / 'package.json').read_text(encoding='utf-8'))
        locked = json.loads((folder / 'package-lock.json').read_text(encoding='utf-8'))
        assert package['version'] == locked['version'] == locked['packages']['']['version'] == metadata
