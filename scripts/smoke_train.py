"""Measure ten maximum-shape updates per stage and reload the saved adapter."""
import argparse
from copy import deepcopy
import json
import math
from pathlib import Path
import subprocess
import sys

from common import config, digest, records
from run_io import atomic_json, writer_lock

ROOT = Path(__file__).resolve().parents[1]
STEPS = 10
MARGIN_BYTES = 256 * 1024**2


def released_training():
    sys.path.insert(0, str(ROOT / "data"))
    from evidence import check_release

    status_path = ROOT / "reports/gate2_status.json"
    state = json.loads(status_path.read_text())
    proof = json.loads((ROOT / "reports/gate2_evidence.json").read_text())
    selection = ROOT / "data/gate2/selection/candidate-selection.jsonl"
    if (state["status"] != "passed" or proof["status"] != "passed" or not proof["verified"] or
            proof["gate2_sha256"] != digest(status_path) or state["selection_sha256"] != digest(selection)):
        raise ValueError("Gate 3 requires a matching Gate 2 release and evidence report")
    rows = records(selection)
    counts = check_release(rows, state["release"], ROOT, ROOT / "data/gate2/releases")
    if counts != {"train.jsonl": 2400, "val.jsonl": 240, "sft.jsonl": 1600, "pair.jsonl": 800}:
        raise ValueError("Unexpected Gate 2 release counts")
    return state["selection_sha256"], state["release"]["files"]


def profiles(initial):
    base = deepcopy(initial)
    yield "baseline", base
    for max_length in (448, 384):
        if max_length < base["train"]["max_seq_len"] and max_length > base["train"]["max_response_tokens"]:
            base = deepcopy(base)
            base["train"]["max_seq_len"] = max_length
            yield f"sequence-{max_length}", base
    if base["train"]["lora_rank"] > 4:
        reduced = deepcopy(base)
        t = reduced["train"]
        t["lora_alpha"] = max(1, round(t["lora_alpha"] * 4 / t["lora_rank"]))
        t["lora_rank"] = 4
        yield "lora-rank-4", reduced


def run_process(log, script, *args):
    command = [sys.executable, str(ROOT / "scripts" / script), *map(str, args)]
    with log.open("w") as output:
        return subprocess.run(command, cwd=ROOT, stdout=output, stderr=subprocess.STDOUT, check=False).returncode


def check_steps(path):
    rows = records(path / "steps.jsonl")
    if [r["step"] for r in rows] != list(range(1, STEPS + 1)):
        raise ValueError(f"Expected {STEPS} actual optimizer updates in {path}")
    if not all(math.isfinite(r["loss"]) and math.isfinite(r["grad_norm"]) for r in rows):
        raise ValueError(f"Non-finite smoke metrics in {path}")
    if not any(r["grad_norm"] > 0 for r in rows):
        raise ValueError(f"No nonzero gradients in {path}")
    summary = json.loads((path / "summary.json").read_text())
    if summary["steps"] != STEPS:
        raise ValueError(f"Optimizer step count does not match the log in {path}")
    return summary["sampled_peak_board_bytes"]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--config", type=Path, default=Path("configs/rtx5070.yaml"))
    args = p.parse_args()
    out = args.out.resolve()
    with writer_lock(ROOT / ".cache/research-gpu.lock"):
        selection_hash, release_hashes = released_training()
        initial = config(args.config)
        limit = initial["hardware"]["board_limit_bytes"]
        out.mkdir(parents=True, exist_ok=False)
        attempts = []
        for name, cfg in profiles(initial):
            folder = out / name
            folder.mkdir()
            cfg_file = folder / "profile.json"
            atomic_json(cfg_file, cfg)
            attempt = dict(variant=name, peaks_bytes={}, status="running")
            attempts.append(attempt)
            atomic_json(out / "attempts.json", attempts)
            paths = {mode: folder / mode for mode in ("sft", "simpo")}

            for mode, path in paths.items():
                log = folder / f"{mode}.log"
                init = ("--init", paths["sft"] / "adapter") if mode == "simpo" else ()
                code = run_process(log, "train.py", mode, "--profile", "--profile-steps", STEPS,
                                   "--keep-profile-adapter", "--config", cfg_file, "--out", path, *init)
                if code:
                    if not (path / "vram-failure.json").is_file():
                        raise RuntimeError(f"{mode} stopped with exit {code}. See {log}")
                    attempt["status"] = "vram_failure"
                    attempt["failure"] = json.loads((path / "vram-failure.json").read_text())
                    break
                peak = check_steps(path)
                attempt["peaks_bytes"][mode] = peak
                if peak >= limit - MARGIN_BYTES:
                    attempt["status"] = "insufficient_margin"
                    break
            else:
                reload_path = folder / "reload"
                reload_log = folder / "reload.log"
                adapter = paths["simpo"] / "adapter"
                if run_process(reload_log, "check_gradient.py", "--config", cfg_file,
                               "--adapter", adapter, "--out", reload_path):
                    raise RuntimeError(f"Adapter reload and gradient parity check failed. See {reload_log}")
                parity = json.loads((reload_path / "summary.json").read_text())
                peak = parity["hardware"]["sampled_peak_board_bytes"]
                attempt["peaks_bytes"]["reload"] = peak
                if peak >= limit - MARGIN_BYTES:
                    attempt["status"] = "insufficient_margin"
                else:
                    attempt["status"] = "passed"
                    summary = dict(status="passed", measurement="maximum_shape", steps_per_stage=STEPS,
                                   config=str(cfg_file), gate2_selection_sha256=selection_hash,
                                   release_sha256=release_hashes, limit_bytes=limit, margin_bytes=MARGIN_BYTES,
                                   attempts=attempts, reload=parity,
                                   saved_adapters={mode: digest(path / "adapter/adapter_model.safetensors")
                                                   for mode, path in paths.items()})
                    atomic_json(out / "attempts.json", attempts)
                    atomic_json(out / "summary.json", summary)
                    print(json.dumps(summary, ensure_ascii=False))
                    return
            atomic_json(out / "attempts.json", attempts)
        raise RuntimeError(f"No maximum-shape profile completed within the memory budget. See {out}")


if __name__ == "__main__":
    main()
