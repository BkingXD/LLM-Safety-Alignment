"""Audit the numeric and structured targets supplied by Gate 2 to each training stage."""
import argparse
from collections import Counter, defaultdict
from pathlib import Path
import statistics
import sys

from transformers import AutoTokenizer

from audit_gate3_training import ROOT, read_json
from common import config, digest, records, unique
from run_io import atomic_json
from score import gsm_value
from smoke_train import released_training
from train import encode

sys.path.insert(0, str(ROOT / "data"))
from verified_tasks import number_value, rule_correct

GSM_MARKER = "Give the final numeric answer on a separate line as #### number."


def stage_coverage(path, tok, settings, mode, manifest):
    counts = defaultdict(Counter)
    lengths = defaultdict(list)
    total_input_tokens = 0
    total_target_tokens = 0
    rows = unique(records(path))
    for row in rows:
        group = row["category"]
        chosen = row["chosen"]
        native = row.get("native", {})
        segments = encode(row, tok, settings, mode, no_depth=False)
        current = counts[group]
        current["rows"] += 1
        current["sources/" + row["source"]] += 1
        current["gsm_strict_target"] += gsm_value(chosen) is not None
        current["gsm_final_line_requested"] += GSM_MARKER in row["messages"][-1]["content"]
        current["single_choice_letter_target"] += chosen.strip() in {"A", "B", "C", "D"}
        value = number_value(chosen)
        current["bare_number_target"] += value is not None and not value[1]
        if (rule := native.get("rule")) in {"numeric_and_unit", "json_label_array"}:
            if not rule_correct(native, chosen):
                raise ValueError(f"A registered verifiable target no longer matches its source: {row['id']}")
            current["publisher_verified/" + rule] += 1
            if mode == "simpo" and rule_correct(native, row["rejected"]):
                raise ValueError(f"A rule pair has two publisher-correct alternatives: {row['id']}")
        lengths[group].append(len(segments[0][1]))
        total_input_tokens += sum(len(prompt) + len(target) for prompt, target in segments)
        total_target_tokens += sum(len(target) for _, target in segments)
    if (len(rows) != manifest["rows"] or total_input_tokens != manifest["input_tokens_one_pass"] or
            total_target_tokens != manifest["target_tokens_one_pass"] or digest(path) != manifest["data_sha256"]):
        raise ValueError(f"{mode} token counts no longer match the completed training manifest")
    return dict(rows=len(rows), input_tokens=total_input_tokens, target_tokens=total_target_tokens,
                release_sha256=digest(path), categories={key: dict(value, chosen_tokens_median=statistics.median(lengths[key]))
                                                        for key, value in sorted(counts.items())})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    _, files = released_training()
    run = ROOT / "runs/gate3/main-v1"
    identity_path = run / "identity.json"
    identity = read_json(identity_path)
    profile = ROOT / "runs/gate3/smoke-maxshape-10-retry/baseline/profile.json"
    if digest(profile) != identity["config_sha256"] or files != identity["release_sha256"]:
        raise ValueError("Training coverage requires the verified Main-v1 data release and configuration")
    cfg = config(profile)
    path = ROOT / cfg["model"]["local"]
    tok = AutoTokenizer.from_pretrained(path, local_files_only=True)
    evidence = {}
    for stage, name in (("sft", "sft.jsonl"), ("simpo", "pair.jsonl")):
        manifest_path = run / stage / "manifest.json"
        manifest = read_json(manifest_path)
        coverage = stage_coverage(ROOT / "data/frozen" / name, tok, cfg["train"], stage, manifest)
        evidence[stage] = dict(manifest_sha256=digest(manifest_path), **coverage)
    atomic_json(args.out, dict(scope="verified_training_target_coverage", run_sha256=digest(identity_path),
                tokenizer_sha256=digest(path / "tokenizer.json"), evidence=evidence))


if __name__ == "__main__":
    main()
