from __future__ import annotations

from pathlib import Path
import yaml


def project_config(storage: Path, name: str) -> Path:
    """Prefer a config shipped with the executing checkout, even if data live elsewhere."""
    checkout = Path(__file__).resolve().parents[2] / "configs" / name
    return checkout if checkout.is_file() else storage / "configs" / name


def load_config(path: str | Path) -> dict:
    path = Path(path)
    with path.open("r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    if not isinstance(cfg, dict):
        raise ValueError(f"Config must be a mapping: {path}")
    return cfg
