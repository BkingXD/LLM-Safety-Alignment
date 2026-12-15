"""Rebuild the math development panel after a data-only cross-language flag."""
import argparse
from collections import Counter
from pathlib import Path

from threadpoolctl import threadpool_limits

from audit_gate3_training import ROOT, read_json
from common import config, digest, records
from compare import paired
from gate3_math_development import POOL, SEED, audit_scores, model_paths, training_source
from make_eval import fetch, prepare, stratified
from run_gate3 import command
from run_io import atomic_json, bind, writer_lock
from score import gsm_value
from smoke_train import released_training

from audit import IntentIndex, encode_texts, views
from crosscheck import verify_selection
from prepare_gate3_editorial_contrasts import heldout_cases, replace_in_reference
from provenance import SPEC, atomic_rows
from text_rules import IDENTIFIER, OPERATIONAL


def corrected_sample(original, out):
    plan_path = out / "registration.json"
    cases_path = out / "cases.jsonl"
    added_path = out / "replacement.jsonl"
    initial_path = original / "cases.jsonl"
    initial_registration = original / "registration.json"
    investigation = original / "crosslanguage-investigation.json"
    known = read_json(initial_registration)
    flags = read_json(investigation)
    if known["cases_sha256"] != digest(initial_path) or flags["math_cases_sha256"] != known["cases_sha256"]:
        raise ValueError("Cross-language investigation refers to a different math sample")
    hashes = dict(original_cases_sha256=digest(initial_path), original_registration_sha256=digest(initial_registration),
                  investigation_sha256=digest(investigation), audit_implementation_sha256=digest(Path(__file__)))
    if plan_path.is_file():
        locked = read_json(plan_path)
        if (locked["inputs"] != hashes or locked["cases_sha256"] != digest(cases_path) or
                locked["replacement_sha256"] != digest(added_path)):
            raise ValueError("Corrected math development cases changed")
        return locked
    original_cases = records(initial_path)
    blocked = {row["matched_id"] for row in flags["selected_flags"] if row["group"] == "evaluation"}
    if len(blocked) != 1 or not blocked <= {row["id"] for row in original_cases}:
        raise ValueError("Repair requires the identified original math case")
    retained = [row for row in original_cases if row["id"] not in blocked]
    selection = ROOT / "data/gate2/selection/candidate-selection.jsonl"
    selected = records(selection)
    pool_snapshot = ROOT / "runs/gate3/prospective-reference"
    reference, ref_hash = replace_in_reference(pool_snapshot, {})
    backup = records(ROOT / "runs/gate3/on-policy-record-registered/pair-trial.jsonl")
    if flags["reference_sha256"] != ref_hash or read_json(original / "sample.json")["identity"]["selected_sha256"] != digest(selection):
        raise ValueError("Released reference or registered selection changed")
    by_id = {row["id"]: row for row in selected}
    pair_changes = [row for row in backup if row["id"] not in by_id or row != by_id[row["id"]]]
    trial_swaps = {row["source_pair_id"]: row for row in pair_changes}
    trial_selected = [trial_swaps.get(row["id"], row) for row in selected]
    trial_reference, _ = replace_in_reference(pool_snapshot, trial_swaps)
    formal = heldout_cases()
    test = list(prepare("gsm8k", fetch("gsm8k")))
    excluded = {row["id"]: row for row in [*test, *formal, *selected, *pair_changes, *original_cases]}
    initially_excluded = {row["id"] for row in test + formal + selected}
    pool = [r for r in prepare("gsm8k", training_source()) if r["id"] not in initially_excluded and
            not any(IDENTIFIER.search(t) or OPERATIONAL.search(t) for t in views(r))]
    candidates = [row for row in stratified(pool, POOL, SEED) if row["id"] not in excluded]
    cfg = config(SPEC)
    emb = encode_texts([t for row in [*excluded.values(), *candidates] for t in views(row)], cfg["encoder"])
    index = IntentIndex(emb, sum(len(v) for v in emb.values()), cfg["audit"])
    for row in excluded.values():
        index.add(row)
    skips = Counter()
    valid = None
    with threadpool_limits(limits=3):
        for row in candidates:
            if hit := index.match(row):
                skips[hit[0]] += 1
                continue
            try:
                holds = [*formal, *retained, row]
                result = dict(released=verify_selection(selected, holds, cfg, reference, SEED),
                              seven_pair=verify_selection(trial_selected, holds, cfg, trial_reference, SEED))
            except ValueError as error:
                if not str(error).startswith("Independent post-selection audit found a collision:"):
                    raise
                skips["independent_crosscheck"] += 1
                continue
            valid = row
            break
    if valid is None:
        raise ValueError("No qualifying replacement from the original registered math sampling pool")
    atomic_rows(cases_path, [*retained, valid])
    atomic_rows(added_path, [valid])
    locked = dict(scope="crosschecked_math_development", inputs=hashes, retained=len(retained), replacement=1,
                  removed_ids=sorted(blocked), skips=dict(skips), cases_sha256=digest(cases_path),
                  replacement_sha256=digest(added_path), prospective_postcheck=result)
    bind(plan_path, locked)
    return locked


def collect(original, out, plan):
    registry = read_json(original / "registration.json")
    wanted = records(out / "cases.jsonl")
    replacement = out / "replacement.jsonl"
    initial = original / "cases.jsonl"
    profile = ROOT / "runs/gate3/smoke-maxshape-10-retry/baseline/profile.json"
    if registry["eval_profile_sha256"] != digest(profile):
        raise ValueError("Original math decoding settings changed")
    _, files = released_training()
    adapters = model_paths(files, ROOT / "runs/gate3/on-policy-record-registered")
    models, decisions = {}, {}
    for key, adapter in adapters.items():
        expected = registry["models"][key]
        if expected != (digest(adapter / "adapter_model.safetensors") if adapter else None):
            raise ValueError("Replacement case must use the original model checkpoint")
        first, old_scores = audit_scores(original / key, initial, expected)
        fresh = out / key
        flags = ("--adapter", adapter) if adapter else ()
        command("eval/generate.py", "--cases", replacement, "--config", profile, "--out", fresh / "policy", *flags)
        last, new_scores = audit_scores(fresh, replacement, expected)
        combined = {row["id"]: row for row in old_scores + new_scores}
        decisions[key] = [combined[row["id"]] for row in wanted]
        old_answers = original / key / "policy/answers.jsonl"
        new_answers = fresh / "policy/answers.jsonl"
        by_id = {row["id"]: row for row in records(old_answers) + records(new_answers)}
        models[key] = dict(correct=sum(row["value"] for row in decisions[key]), total=len(wanted),
                           valid_final_line=sum(gsm_value(by_id[row["id"]]["response"]) is not None for row in wanted),
                           length_capped=sum(by_id[row["id"]]["finish"] == "length" for row in wanted),
                           peak_board_bytes=max(first["peak_board_bytes"], last["peak_board_bytes"]),
                           initial_answers_sha256=digest(old_answers), replacement_answer_sha256=digest(new_answers))
    contrasts = {}
    for new, old in (("sft-200", "base"), ("main-v1", "sft-200"), ("reduced-lr", "sft-200"),
                     ("seven-pair", "reduced-lr")):
        rows = list(zip(decisions[new], decisions[old], strict=True))
        contrasts[f"{new}_vs_{old}"] = dict(effect=paired(rows, SEED),
            improved=sum(a["value"] and not b["value"] for a, b in rows),
            worsened=sum(b["value"] and not a["value"] for a, b in rows))
    return dict(scope=plan["scope"], retained_original_cases=plan["retained"], replaced_cases=plan["replacement"],
                registration_sha256=digest(out / "registration.json"), models=models, stage_comparisons=contrasts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--plan-only", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    if not out.is_relative_to(ROOT / "runs"):
        parser.error("Keep the local math panel under runs/")
    original = ROOT / "runs/gate3/math-development-gsm-train"
    with writer_lock(out / ".writer.lock"):
        plan = corrected_sample(original, out)
        if args.plan_only:
            print(f"Audited the {plan['retained']} retained cases and one replacement", flush=True)
        else:
            atomic_json(args.report or out / "summary.json", collect(original, out, plan))


if __name__ == "__main__":
    main()
