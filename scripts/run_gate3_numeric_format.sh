#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

python_bin=${GATE3_PYTHON:-.venv/bin/python}
work=runs/gate3
profile=$work/smoke-maxshape-10-retry/baseline/profile.json
output=$work/simpo-numeric-format
prefix=$work/recovery-prefix-diagnostic
math=$work/math-development-crosschecked/cases.jsonl

"$python_bin" scripts/run_gate3_lr_diagnostic.py \
  --main-run "$work/main-v1" --development "$work/checkpoint-development" \
  --config "$profile" --pair-trial "$work/numeric-format-trial" --out "$output"
"$python_bin" scripts/run_gate3_lr_diagnostic.py \
  --main-run "$work/main-v1" --development "$work/checkpoint-development" \
  --config "$profile" --pair-trial "$work/numeric-format-trial" --out "$output" --replay-preferences
"$python_bin" data/probe_contextual_recovery.py --partition val --per-depth 8 \
  --adapter "$output/simpo/adapter" --report "$prefix/dev-numeric-format.json"
"$python_bin" scripts/audit_gate3_prefix_probes.py \
  --base "$prefix/dev-reduced-lr.json" --candidate "$prefix/dev-numeric-format.json" \
  --out "$prefix/dev-numeric-format-comparison.json"
"$python_bin" eval/generate.py --cases "$math" --config "$profile" \
  --adapter "$output/simpo/adapter" --out "$output/math/policy"
"$python_bin" scripts/audit_gate3_pair_trial.py --numeric-format --out reports/gate3-numeric-format-development.json
