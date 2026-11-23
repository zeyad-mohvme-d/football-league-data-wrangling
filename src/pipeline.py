"""One-command pipeline.

Owner: Validation & publishing lead.

    python -m src.pipeline                      # verify raw hashes, then run every stage offline
    python -m src.pipeline --download           # fetch missing raw snapshots first, then run
    python -m src.pipeline --download-sample 10 # examiner check: 10 records/source -> data/raw_sample/
    python -m src.pipeline --stage cleaning     # re-run ONE stage from saved interim data
    python -m src.pipeline --from-stage cleaning  # re-run a stage and everything after it
    python -m src.pipeline --verify-only        # only re-hash raw files against MANIFEST.csv

Stage order (the project's 6 steps + profiling, figures, publishing):
  ingestion -> dates -> transformation -> cleaning -> integration -> aggregates
  -> validation -> profiling -> visualization -> publishing
"""
from __future__ import annotations

import argparse
import sys
import time

from . import (acquire, profiling, publishing, stage1_ingestion, stage2_dates, stage3_transformation,
               stage4_cleaning, stage5_integration, stage6_validation, visualization)
from .common import Manifest, get_logger

STAGES = {
    "ingestion": stage1_ingestion.run,
    "dates": stage2_dates.run,
    "transformation": stage3_transformation.run,
    "cleaning": stage4_cleaning.run,
    "integration": stage5_integration.run,
    "aggregates": stage3_transformation.run_aggregates,
    "validation": stage6_validation.run,
    "profiling": profiling.run,
    "visualization": visualization.run,
    "publishing": publishing.run,
}


def verify_raw(log) -> bool:
    res = Manifest().verify()
    bad = res[~res["ok"]]
    log.info("raw check: %d files in MANIFEST, %d hash mismatches", len(res), len(bad))
    for _, r in bad.iterrows():
        log.error("HASH MISMATCH %s expected %s got %s", r["file"], r["expected"][:12], r["actual"][:12])
    return bad.empty


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Football League Results & Team Dataset pipeline")
    ap.add_argument("--download", action="store_true", help="download raw files that are not cached yet")
    ap.add_argument("--download-sample", type=int, metavar="N", help="download N records per source to raw_sample")
    ap.add_argument("--stage", choices=list(STAGES), help="run only this stage")
    ap.add_argument("--from-stage", choices=list(STAGES), help="run this stage and all later ones")
    ap.add_argument("--verify-only", action="store_true")
    a = ap.parse_args(argv)
    log = get_logger()
    log.info("=" * 70)
    log.info("pipeline start: %s", " ".join(sys.argv[1:]) or "(full offline run)")

    if a.download_sample:
        acquire.download_sample(a.download_sample)
        return 0
    if a.download:
        acquire.download_all()
    if not verify_raw(log):
        log.error("raw files do not match MANIFEST.csv - stopping (raw is sacred)")
        return 1
    if a.verify_only:
        return 0

    names = list(STAGES)
    if a.stage:
        names = [a.stage]
    elif a.from_stage:
        names = names[names.index(a.from_stage):]
    t0 = time.time()
    for name in names:
        t = time.time()
        log.info("---- stage %s", name)
        STAGES[name]()
        log.info("---- stage %s done in %.1f s", name, time.time() - t)
    log.info("pipeline finished in %.1f s", time.time() - t0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
