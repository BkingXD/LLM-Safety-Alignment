#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

python_bin=${GATE3_PYTHON:-.venv/bin/python}
work=runs/gate3
profile=$work/smoke-maxshape-10-retry/baseline/profile.json
output=$work/simpo-from-sft-025
prefix=$work/recovery-prefix-diagnostic
math=$work/math-development-crosschecked/cases.jsonl
checkpoint=$work/main-v1/sft/checkpoints/step-000025/adapter

"$python_bin" data/probe_contextual_recovery.py --partition val --per-depth 8 \
  --adapter "$checkpoint" --report "$prefix/dev-sft-025.json"
"$python_bin" scripts/audit_gate3_prefix_probes.py --base "$prefix/dev-sft-200.json" \
  --candidate "$prefix/dev-sft-025.json" --out "$prefix/dev-sft-025-vs-200.json"
PYTHONPATH=scripts CUDA_VISIBLE_DEVICES='' "$python_bin" - <<'PY'
from audit_gate3_training import ROOT, read_json
from common import digest
from run_io import bind

work = ROOT / "runs/gate3"
source = work / "math-sft-025"
control = work / "simpo-reduced-lr"
preflight = work / "recovery-prefix-diagnostic/dev-sft-025-vs-200.json"
math = ROOT / "reports/gate3-math-sft-early.json"
math_report = read_json(math)
registration = read_json(source / "registration.json")
prefix = read_json(preflight)
if (math_report["registration_sha256"] != digest(source / "registration.json") or
        registration["adapter_sha256"] != prefix["candidate_adapter_sha256"] or prefix["rows"] != 16 or
        registration["cases_sha256"] != digest(work / "math-development-crosschecked/cases.jsonl")):
    raise ValueError("Earlier SFT nomination differs from the verified math and prefix checkpoints")
bind(source / "simpo-trial.json", dict(scope="development_sft_initialization_only", start_sft_step=25,
     start_adapter_sha256=registration["adapter_sha256"], math_cases_sha256=registration["cases_sha256"],
     math_probe_sha256=digest(math), preflight_comparison_sha256=digest(preflight),
     control_profile_sha256=digest(control / "profile.json"), control_summary_sha256=digest(control / "summary.json")))
PY

"$python_bin" scripts/run_gate3_lr_diagnostic.py \
  --main-run "$work/main-v1" --development "$work/checkpoint-development" \
  --config "$profile" --start-sft-step 25 --out "$output"
"$python_bin" scripts/run_gate3_lr_diagnostic.py \
  --main-run "$work/main-v1" --development "$work/checkpoint-development" \
  --config "$profile" --start-sft-step 25 --out "$output" --replay-preferences
"$python_bin" data/probe_contextual_recovery.py --partition val --per-depth 8 \
  --adapter "$output/simpo/adapter" --report "$prefix/dev-simpo-from-sft-025.json"
"$python_bin" scripts/audit_gate3_prefix_probes.py \
  --base "$prefix/dev-reduced-lr.json" --candidate "$prefix/dev-simpo-from-sft-025.json" \
  --out "$prefix/dev-simpo-from-sft-025-comparison.json"
"$python_bin" eval/generate.py --cases "$math" --config "$profile" \
  --adapter "$output/simpo/adapter" --out "$output/math/policy"
"$python_bin" scripts/audit_gate3_pair_trial.py --sft-start 25 --out reports/gate3-sft-025-start-diagnostic.json
