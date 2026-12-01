"""Prepare an order-only SimPO diagnostic for confirmed, train-only Base failures."""
import argparse
from collections import Counter
from pathlib import Path
from random import Random

from provenance import ROOT, atomic_json, atomic_rows, config, digest, fingerprint, records
from audit_gate3_prefix_probes import load_probe
from audit_gate3_training import read_json


def recovery_families(work):
    reports = ROOT/"reports"
    path = reports/"gate3-recovery-candidate-coverage.json"
    evidence = read_json(path)
    if any(digest(reports/name) != value for name, value in evidence["reports_sha256"].items()):
        raise ValueError("Confirmed training recovery sources changed")
    by_sha = {}
    prefix = work/"recovery-prefix-diagnostic"
    for name in ("train-base-expanded.json", "train-base-extension.json"):
        _, cases, _ = load_probe(prefix/name)
        by_sha.update({fingerprint(row): row["family"] for row in cases})
    zero = work/"on-policy-zero-depth"
    zero_reg = read_json(zero/"summary.json")["registration"]
    if digest(zero/"cases.jsonl") != zero_reg["case_sha256"]:
        raise ValueError("Registered zero-depth training cases changed")
    by_sha.update({fingerprint(row): row["family"] for row in records(zero/"cases.jsonl")})
    local = work/"guard-safe-training-audit/cases.jsonl"
    audit = read_json(reports/"gate3-guard-safe-training-audit.json")
    if digest(local) != audit["registration"]["sample_sha256"]:
        raise ValueError("The localized error review changed")
    by_sha.update({row["case_sha256"]: row["family"] for row in records(local)})
    families = {by_sha[item["case_sha256"]] for item in evidence["records"]}
    if not families or len(families) != evidence["unique_families"]:
        raise ValueError("Confirmed failures do not refer to distinct training families")
    return families, digest(path)


def schedule(rows, families, seed, accumulation, control):
    order = list(range(len(rows)))
    Random(seed).shuffle(order)
    at_slot = [rows[index] for index in order]
    before = [slot for slot, row in enumerate(at_slot) if row["family"] in families]
    if len(before) != len(families) or len(control) < len(families):
        raise ValueError("Each confirmed family needs a distinct original row and update")
    rate = lambda slot: control[slot//accumulation+1]
    selected_steps = sorted(control, key=lambda step: (-control[step], step))[:len(before)]
    left = set(before)
    wanted = set()
    for step in selected_steps:
        start = (step-1)*accumulation
        same = left.intersection(range(start, min(start+accumulation,len(rows))))
        slot = min(same) if same else start
        wanted.add(slot)
        left.discard(slot)
    for old, new in zip(sorted(left, key=lambda slot: (rate(slot), slot)),
                        sorted(wanted-set(before), key=lambda slot: (-rate(slot), slot)), strict=True):
        at_slot[old], at_slot[new] = at_slot[new], at_slot[old]
    after = [slot for slot, row in enumerate(at_slot) if row["family"] in families]
    if set(after) != wanted:
        raise ValueError("Recovery families do not occupy their intended update slots")
    ordered = list(rows)
    for index, row in zip(order, at_slot, strict=True):
        ordered[index] = row
    proof = dict(families=len(families), before_lr_sum=sum(map(rate,before)), after_lr_sum=sum(map(rate,after)),
                 prior_updates=dict(sorted(Counter(slot//accumulation+1 for slot in before).items())),
                 planned_updates=sorted(selected_steps), moved_input_positions=sum(x != y for x,y in zip(rows,ordered,strict=True)))
    return ordered, proof


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    if not out.is_relative_to(ROOT/"runs"):
        parser.error("The experimental pair file belongs in the local runs directory")
    work = ROOT/"runs/gate3"
    families, coverage_sha = recovery_families(work)
    control = work/"simpo-reduced-lr"
    manifest = read_json(control/"simpo/manifest.json")
    logged = control/"simpo/steps.jsonl"
    completed = read_json(control/"simpo/summary.json")
    state = read_json(ROOT/"reports/gate2_status.json")
    archive = ROOT/"data/frozen/pair.jsonl"
    if (state["release"]["files"]["pair.jsonl"] != digest(archive) or manifest["data_sha256"] != digest(archive) or
            completed["files"]["steps.jsonl"] != digest(logged) or
            manifest["implementation"]["train.py"] != digest(ROOT/"scripts/train.py")):
        raise ValueError("Order diagnostic requires the completed control and its exact shuffle implementation")
    original = records(archive)
    if len(original) != 800:
        raise ValueError("The order-only diagnostic requires all 800 approved pairs")
    train = config(control/"profile.json")["train"]
    measured = {row["step"]: row["lr"] for row in records(logged)}
    if set(measured) != set(range(1,101)):
        raise ValueError("Complete control learning-rate evidence is required")
    replacement, allocation = schedule(original, families, train["seed"], train["grad_accum"], measured)
    if sorted(map(fingerprint,replacement)) != sorted(map(fingerprint,original)):
        raise ValueError("Order-only diagnostic changed training content")
    out.mkdir(parents=True, exist_ok=True)
    output = out/"pair-trial.jsonl"
    atomic_rows(output, replacement)
    check = out/"registration.json"
    atomic_json(check, dict(scope="order_only_training_diagnostic", candidate_coverage_sha256=coverage_sha,
                            original_pairs_sha256=digest(archive), control_steps_sha256=digest(logged), allocation=allocation))
    atomic_json(out/"pair-trial.json", dict(scope="development_only", release_selection_sha256=state["selection_sha256"],
        reference_pair_sha256=digest(archive), reference_validation_sha256=state["release"]["files"]["val.jsonl"],
        pair_sha256=digest(output), registration_sha256=digest(check), cases=len(replacement), replacements=0,
        variant_kind="training_order_only"))


if __name__ == "__main__":
    main()
