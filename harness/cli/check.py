"""Check one installed benchmark before running adaptation and judging."""

from __future__ import annotations

import argparse

from harness.cli._common import make_adapter
from harness.preflight import check


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--bench", choices=("jb", "lab", "wb"), required=True)
    p.add_argument("--subset", choices=("office", "web", "code"))
    p.add_argument("--substrate", choices=("oc", "cx"), default="oc")
    args = p.parse_args(argv)
    try:
        adapter = make_adapter(args.bench, args.subset, args.substrate)
        errors = check(adapter, judge=True)
    except (OSError, RuntimeError, ValueError) as exc:
        errors = [str(exc)]
    for error in errors:
        print(f"FAIL: {error}")
    if errors:
        print(f"Setup incomplete: {len(errors)} issue(s). See docs/BENCHMARKS.md.")
        return 1
    print(
        f"Ready: {adapter.spec.name}/{args.substrate}; {len(adapter.tasks())} tasks. "
        "Model access is not exercised; the first real run is the first model call."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
