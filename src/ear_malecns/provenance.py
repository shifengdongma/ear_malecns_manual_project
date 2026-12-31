from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
from tempfile import NamedTemporaryFile
from datetime import datetime, timezone
from pathlib import Path


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')


def write_pointer(path: Path, data: dict) -> None:
    """Publish a complete JSON index without exposing an intermediate write."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(prefix=".latest-", dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8"))
        except Exception:
            stream.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def code_fingerprints() -> dict[str, str]:
    """Fingerprint the imported package rather than storage-drive source files."""
    package = Path(__file__).resolve().parent
    return {f"ear_malecns/{p.name}": sha256(p) for p in sorted(package.iterdir())
            if p.is_file() and p.suffix in {".py", ".html", ".js", ".css"}}


def manifest(files: list[Path], **metadata) -> dict:
    packages = {}
    for name in ['ear-malecns', 'numpy', 'scipy', 'pandas', 'brian2', 'neuprint-python', 'networkx', 'pyarrow', 'h5py']:
        try:
            packages[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            packages[name] = 'not installed'
    return {'created_utc': datetime.now(timezone.utc).isoformat(),
            'packages': packages, 'files': {p.name: sha256(p) for p in files}, **metadata}


def verify_manifest(directory: Path) -> dict:
    meta = json.loads((directory / 'manifest.json').read_text(encoding='utf-8'))
    for name, expected in meta['files'].items():
        if Path(name).name != name:
            raise ValueError('Manifest file entries must be local filenames')
        path = directory / name
        if not path.is_file() or sha256(path) != expected:
            raise ValueError(f'Frozen data checksum mismatch: {name}')
    return meta
