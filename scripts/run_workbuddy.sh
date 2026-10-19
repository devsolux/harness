#!/usr/bin/env bash

# Research only: run WorkBuddy-Bench with preflight, adaptation, judging, and reporting.
# The operator must explicitly export HARNESS_ALLOW_REFERENCE_EXECUTION=1.
#   bash scripts/run_workbuddy.sh                                          # every task
#   bash scripts/run_workbuddy.sh --only-domains doc-ops --max-tasks 1
# Settings: SUBSTRATE=oc|cx  SUBSET=office|web|code  K=1  MODE=parallel|sequential
# Extra arguments go to the adaptation command; help and --dry-run execute no checks.
set -euo pipefail
cd "$(dirname "$0")/.."
SUBSTRATE=${SUBSTRATE:-oc}
SUBSET=${SUBSET:-office}
K=${K:-1}
MODE=${MODE:-parallel}
run=(--bench wb --subset "$SUBSET" --substrate "$SUBSTRATE" --k "$K" --mode "$MODE")

for arg in "$@"; do
    if [[ "$arg" == "--dry-run" || "$arg" == "--help" || "$arg" == "-h" ]]; then
        exec harness-research "${run[@]}" "$@"
    fi
done

harness-research "${run[@]}" "$@"
harness-judge "${run[@]}"
harness-report "${run[@]}"
