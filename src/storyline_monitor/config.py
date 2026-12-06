"""Definitions (frozen trigger settings) and the experiments of a deployment."""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
CLIMATES = ("hist", "cont", "p2k")


def definitions(name: str) -> dict:
    """A profile from definitions/ (or a .yml path), with what it `extends` merged in underneath."""
    p = Path(name)
    if p.suffix not in (".yml", ".yaml"):
        p = ROOT / "definitions" / f"{name}.yml"
    return _published(_load(p) | {"name": p.stem}, p.parent)


def _load(p: Path) -> dict:
    d = yaml.safe_load(p.read_text())
    base = d.pop("extends", None)
    return _merge(_load(p.with_name(f"{base}.yml")), d) if base else d


def _merge(base: dict, over: dict) -> dict:
    """over laid on base, key by key at every depth."""
    return base | {k: _merge(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
                   for k, v in over.items()}


def _published(d: dict, root: Path) -> dict:
    """Lay the regional definitions of the files in `published:` under the profile's own `regions:` (which win
    per region and kind), and keep each region's sources in `sources:`."""
    regions, sources = {}, {}
    for name in d.get("published") or []:
        for e in yaml.safe_load((root / f"{name}.yml").read_text()):
            for key in e["regions"]:
                for kind, values in e.items():
                    if kind not in ("regions", "source", "note"):
                        regions.setdefault(key, {}).setdefault(kind, {}).update(values)
                sources.setdefault(key, []).append(e["source"])
    for key, kinds in (d.get("regions") or {}).items():
        for kind, values in kinds.items():
            regions.setdefault(key, {}).setdefault(kind, {}).update(values)
        sources.setdefault(key, []).append(f"profile {d['name']}")
    return d | {"regions": regions, "sources": sources}


def experiments(path) -> dict:
    """experiments.yml: FDB keys, members and one entry per climate (hist, cont, p2k)."""
    d = yaml.safe_load(Path(path).read_text())
    missing = [c for c in CLIMATES if c not in d.get("climates", {})]
    if missing:
        raise ValueError(f"{path}: no entry for climate(s) {missing}")
    for c, e in d["climates"].items():
        for k in ("experiment", "expver", "fdb_home"):
            if not e.get(k):
                raise ValueError(f"{path}: climates.{c}.{k} is empty")
    d.setdefault("members", [1, 2, 3, 4, 5])
    return d


def shell(path, climate) -> str:
    """One climate of experiments.yml as shell assignments, for the driver."""
    import shlex

    d = experiments(path)
    e = d["climates"][climate]
    v = {"EXPERIMENT": e["experiment"], "EXPVER": str(e["expver"]), "FDB_HOME": e["fdb_home"],
         "CDD_DIR": e.get("cdd_dir") or "", "EXPID": e.get("expid") or "", "FDB_KEYS": d["fdb_keys"],
         "MEMBERS": " ".join(map(str, d["members"]))}
    return "\n".join(f"X_{k}={shlex.quote(x)}" for k, x in v.items())
