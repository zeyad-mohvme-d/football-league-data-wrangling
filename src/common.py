"""Shared infrastructure used by every stage.

Owner: Validation & publishing lead (config, logging) + Files & profiling lead (manifest).

* load_config()       - reads config.yaml once
* get_logger()        - logging to logs/pipeline.log with UTC timestamps
* sha256_of()         - file hash used by the manifest
* Manifest            - data/raw/MANIFEST.csv (file, source_url, retrieved_at_utc, sha256, rows, notes)
* Changelog           - reports/cleaning_changelog.csv (step, column, rule, rows_affected, before/after)
* save_rejected()     - every dropped row is saved with a reject_reason column
"""
from __future__ import annotations

import hashlib
import logging
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parent.parent

_CONFIG: dict | None = None


def load_config() -> dict:
    """Read config.yaml (cached after the first call)."""
    global _CONFIG
    if _CONFIG is None:
        with open(ROOT / "config.yaml", encoding="utf-8") as fh:
            _CONFIG = yaml.safe_load(fh)
    return _CONFIG


def path(key: str) -> Path:
    """Absolute path for a key of the `paths` section, created if it is a folder."""
    p = ROOT / load_config()["paths"][key]
    if p.suffix == "":
        p.mkdir(parents=True, exist_ok=True)
    else:
        p.parent.mkdir(parents=True, exist_ok=True)
    return p


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc_today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


# ---------------------------------------------------------------- logging
class _UTCFormatter(logging.Formatter):
    converter = time.gmtime  # every timestamp in the log is UTC

    def formatTime(self, record, datefmt=None):  # noqa: N802 (logging API name)
        return time.strftime("%Y-%m-%dT%H:%M:%S", self.converter(record.created)) + "Z"


def get_logger(name: str = "pipeline") -> logging.Logger:
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    fmt = _UTCFormatter("%(asctime)s | %(levelname)-7s | %(name)-14s | %(message)s")
    fh = logging.FileHandler(path("logs"), encoding="utf-8")
    fh.setFormatter(fmt)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    logger.addHandler(fh)
    logger.addHandler(sh)
    logger.propagate = False
    return logger


def stage_logger(stage: str) -> logging.Logger:
    """Child logger so every log line shows which stage wrote it."""
    parent = get_logger()
    child = logging.getLogger(f"pipeline.{stage}")
    if not child.handlers:
        for h in parent.handlers:
            child.addHandler(h)
        child.setLevel(logging.INFO)
        child.propagate = False
    return child


# ---------------------------------------------------------------- hashing / manifest
def sha256_of(file_path: Path) -> str:
    h = hashlib.sha256()
    with open(file_path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


MANIFEST_COLUMNS = ["file", "source", "source_url", "retrieved_at_utc", "sha256", "rows", "notes"]


class Manifest:
    """data/raw/MANIFEST.csv - one line per raw snapshot. Raw files are never edited."""

    def __init__(self, manifest_path: Path | None = None):
        self.path = manifest_path or path("manifest")
        if self.path.exists():
            self.df = pd.read_csv(self.path, dtype=str).fillna("")
        else:
            self.df = pd.DataFrame(columns=MANIFEST_COLUMNS)

    def has_url(self, url: str) -> bool:
        return bool((self.df["source_url"] == url).any())

    def file_for_url(self, url: str) -> Path | None:
        hit = self.df[self.df["source_url"] == url]
        if hit.empty:
            return None
        return self.path.parent / hit.iloc[-1]["file"]

    def files_for_source(self, source: str) -> pd.DataFrame:
        return self.df[self.df["source"] == source].copy()

    def add(self, file_path: Path, source: str, url: str, rows: int, notes: str = "") -> None:
        rel = file_path.relative_to(self.path.parent).as_posix()
        row = {
            "file": rel,
            "source": source,
            "source_url": url,
            "retrieved_at_utc": utc_now_iso(),
            "sha256": sha256_of(file_path),
            "rows": str(rows),
            "notes": notes,
        }
        self.df = pd.concat([self.df[self.df["file"] != rel], pd.DataFrame([row])], ignore_index=True)
        self.save()

    def save(self) -> None:
        self.df[MANIFEST_COLUMNS].to_csv(self.path, index=False)

    def verify(self) -> pd.DataFrame:
        """Re-hash every raw file and compare with the manifest ('raw is sacred')."""
        out = []
        for _, r in self.df.iterrows():
            f = self.path.parent / r["file"]
            actual = sha256_of(f) if f.exists() else "MISSING"
            out.append({"file": r["file"], "expected": r["sha256"], "actual": actual,
                        "ok": actual == r["sha256"]})
        return pd.DataFrame(out)


# ---------------------------------------------------------------- change log
CHANGELOG_COLUMNS = ["stage", "step", "column", "rule", "rows_affected", "before_example", "after_example"]


class Changelog:
    """reports/cleaning_changelog.csv. Re-running a stage replaces only that stage's rows."""

    def __init__(self):
        self.path = path("reports") / "cleaning_changelog.csv"

    def reset_stage(self, stage: str) -> None:
        if self.path.exists():
            df = pd.read_csv(self.path, dtype=str)
            df[df["stage"] != stage].to_csv(self.path, index=False)

    def log(self, stage: str, step: str, column: str, rule: str, rows_affected: int,
            before="", after="") -> None:
        row = pd.DataFrame([{
            "stage": stage, "step": step, "column": column, "rule": rule,
            "rows_affected": int(rows_affected),
            "before_example": "" if before is None else str(before),
            "after_example": "" if after is None else str(after),
        }])
        if self.path.exists():
            row = pd.concat([pd.read_csv(self.path, dtype=str), row.astype(str)], ignore_index=True)
        row[CHANGELOG_COLUMNS].to_csv(self.path, index=False)


def save_rejected(df: pd.DataFrame, name: str, reason_col: str = "reject_reason") -> Path:
    """Rejected is not deleted: write the dropped rows with their reason."""
    assert reason_col in df.columns, "rejected rows need a reject_reason column"
    out = path("rejected") / f"{name}.csv"
    df.to_csv(out, index=False, encoding="utf-8")
    return out


def read_interim(name: str, **kw) -> pd.DataFrame:
    return pd.read_csv(path("interim") / name, encoding="utf-8", **kw)


def write_interim(df: pd.DataFrame, name: str) -> Path:
    out = path("interim") / name
    df.to_csv(out, index=False, encoding="utf-8")
    return out


def md_table(df: pd.DataFrame, index: bool = True) -> str:
    """Markdown table without the optional 'tabulate' dependency."""
    d = df.reset_index() if index else df
    cols = [str(c) for c in d.columns]
    out = ["| " + " | ".join(cols) + " |", "|" + "|".join("---" for _ in cols) + "|"]
    for _, r in d.iterrows():
        out.append("| " + " | ".join("" if pd.isna(v) else str(v) for v in r.tolist()) + " |")
    return "\n".join(out)
