"""Loading configuration and secrets."""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

HOUSES = ("alliance", "horde", "blackwater")


@dataclass
class Config:
    raw: dict
    path: Path

    def __getitem__(self, key):
        return self.raw[key]

    @property
    def api(self) -> dict:
        return self.raw["api"]

    @property
    def fees(self) -> dict:
        return self.raw["fees"]

    @property
    def strategy(self) -> dict:
        return self.raw["strategy"]

    @property
    def active_houses(self) -> tuple[str, ...]:
        """Houses that are collected and shown (config [houses] active)."""
        act = self.raw.get("houses", {}).get("active")
        return tuple(h for h in HOUSES if act is None or h in act)

    def cut(self, house: str) -> float:
        return float(self.fees["cut"][house])

    def deposit_rate(self, house: str) -> float:
        return float(self.fees["deposit_rate"][house])


def load_config(path: str | Path = "config.toml") -> Config:
    path = Path(path)
    with path.open("rb") as f:
        raw = tomllib.load(f)
    return Config(raw=raw, path=path)


def load_dotenv(path: str | Path = ".env") -> None:
    """Minimal .env loader (KEY=VALUE lines); does not override existing env vars."""
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def credentials() -> tuple[str, str] | None:
    cid = os.environ.get("BLIZZARD_CLIENT_ID", "").strip()
    secret = os.environ.get("BLIZZARD_CLIENT_SECRET", "").strip()
    if not cid or not secret:
        return None
    return cid, secret
