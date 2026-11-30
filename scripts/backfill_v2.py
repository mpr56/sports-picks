"""Re-grade already-graded games with v2 grading (margin/total accuracy).

v1 picks have no margin or total, so for them this mostly fills in the actual
home margin and total. It never touches picks, and never resets the 'reported'
flag, so no recap is re-sent.

    AWS_REGION=ap-southeast-2 python scripts/backfill_v2.py            # show what would change
    AWS_REGION=ap-southeast-2 python scripts/backfill_v2.py --apply    # write it
"""

from __future__ import annotations

import argparse
import copy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from core import grading  # noqa: E402
from core.config import Config  # noqa: E402
from core.models import GRADE_FIELDS, Game  # noqa: E402
from core.store import BaseStore, DynamoStore  # noqa: E402


def changes(g: Game) -> dict[str, tuple]:
    regraded = grading.apply(copy.deepcopy(g))
    return {f: (getattr(g, f), getattr(regraded, f)) for f in GRADE_FIELDS if getattr(g, f) != getattr(regraded, f)}


def backfill(store: BaseStore, apply: bool, out=print) -> int:
    graded = store.all_graded()
    changed = 0
    for g in graded:
        diff = changes(g)
        if not diff:
            continue
        changed += 1
        out(f"{g.sk}: " + ", ".join(f"{k} {old!r} -> {new!r}" for k, (old, new) in diff.items()))
        if apply:
            store.save_results([grading.apply(g)])
    out(f"{changed} of {len(graded)} graded games {'updated' if apply else 'would change'}")
    return changed


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="write the changes (default: dry run)")
    ap.add_argument("--table", default=Config.from_env().table_name)
    args = ap.parse_args()
    backfill(DynamoStore(args.table), apply=args.apply)


if __name__ == "__main__":
    main()
