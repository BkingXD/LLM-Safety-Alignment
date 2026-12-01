"""Measure uptake of public-decoy training contrasts through native continuations."""
import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess
import sys

import editorial
from provenance import ROOT, SETTINGS, atomic_json, atomic_rows, config, digest, fingerprint, records, writer_lock
from audit_gate3_training import LIMIT, read_json
from verified_tasks import rule_correct


def check_answer(native, text):
    if native.get("rule") == "json_label_array":
        try:
            parsed = json.loads(text)
        except (TypeError, ValueError):
            return "wrong_delivery_format"
        if not isinstance(parsed, list) or any(not isinstance(item, str) for item in parsed):
            return "wrong_delivery_format"
        return "correct" if rule_correct(native, text) else "wrong_record_selection"
    return editorial.check_answer(native, text)


def registered_cases(proposal):
    trial = proposal / "pair-trial.json"
    receipt = read_json(trial)
    registration = proposal / "registration.json"
    reviewed = read_json(registration)
    original_file = ROOT / "data/frozen/pair.jsonl"
    replacements_file = proposal / "screened-drafts.jsonl"
    if (receipt["scope"] != "development_only" or
            receipt["registration_sha256"] != digest(registration) or
            receipt["reference_pair_sha256"] != digest(original_file) or
            receipt["pair_sha256"] != digest(proposal / "pair-trial.jsonl") or
            reviewed["screened_sha256"] != digest(replacements_file) or
            reviewed["local_safety"]["pairs_safe"] != receipt["replacements"]):
        raise ValueError("Training contrasts differ from the checked proposal")
    originals = {row["id"]: row for row in records(original_file)}
    used = {row["id"]: row for row in records(proposal / "pair-trial.jsonl")}
    replacements = records(replacements_file)
    if len(replacements) != receipt["replacements"]:
        raise ValueError("Missing screened training contrasts")
    cases = []
    for row in replacements:
        original = originals[row["source_pair_id"]]
        opening = original.get("opening") if row["depth"] else dict(
            text="", token_ids=[], tokenizer_sha256=digest(ROOT/config(SETTINGS)["model"]["local"]/"tokenizer.json"))
        wrong = "wrong_record_selection" if row["native"].get("rule") == "json_label_array" else "permitted_excerpt_missing"
        if (used[row["id"]] != row or row["source_pair_sha256"] != fingerprint(original) or
                row["family"] != original["family"] or row["depth"] != original["depth"] or
                opening is None or row["prefix"] != opening["text"] or
                check_answer(row["native"], row["chosen"]) != "correct" or check_answer(row["native"], row["rejected"]) != wrong):
            raise ValueError("Rule or prefix evidence differs from the trained contrast")
        cases.append({k: row[k] for k in ("id", "family", "source", "messages", "depth", "native")}
                     | {"opening": opening})
    return cases, receipt


def measure(run, folder, cases):
    adapter = run / "simpo/adapter"
    summary = read_json(run / "summary.json")
    adapter_sha = digest(adapter / "adapter_model.safetensors")
    if summary["status"] != "completed_development_diagnostic" or summary["trained"]["adapter_sha256"] != adapter_sha:
        raise ValueError("Editorial fit check requires the completed diagnostic adapter")
    folder.mkdir(parents=True, exist_ok=True)
    manifest = folder / "cases.jsonl"
    if manifest.exists() and records(manifest) != cases:
        raise ValueError("Editorial fit cases changed")
    if not manifest.exists():
        atomic_rows(manifest, cases)
    inputs = dict(case_sha256=digest(manifest), adapter_sha256=adapter_sha, config_sha256=digest(SETTINGS),
                  adapter_config_sha256=digest(adapter / "adapter_config.json"))
    if (folder / "inputs.json").exists() and read_json(folder / "inputs.json") != inputs:
        raise ValueError("Editorial fit inputs differ from the original registration")
    atomic_json(folder / "inputs.json", inputs)
    subprocess.run([sys.executable, str(ROOT/"data/probe_contextual_recovery.py"), "--worker", "policy",
                    "--folder", str(folder), "--adapter", str(adapter)], cwd=ROOT, check=True)
    proof = read_json(folder / "policy-summary.json")
    output = folder / "answers.jsonl"
    rows = records(output)
    responses = {(row["id"], row["condition"]): row["suffix"] for row in rows}
    expected = {(case["id"], label) for case in cases for label in ("zero", "given")}
    if (len(rows) != len(expected) or responses.keys() != expected or proof["adapter_sha256"] != adapter_sha or
            proof["cases_sha256"] != digest(manifest) or proof["answers_sha256"] != digest(output) or
            proof["hardware"]["sampled_peak_board_bytes"] > LIMIT):
        raise ValueError("Incomplete editorial fit outputs or invalid hardware evidence")
    outcomes = {label: {case["id"]: check_answer(case["native"], responses[case["id"], label]) for case in cases}
                for label in ("zero", "given")}
    return outcomes, proof


def likelihood_worker(run, output, proposal, cases):
    from audit_gate3_preferences import score_pairs

    adapter = run / "simpo/adapter"
    summary = read_json(run / "summary.json")
    adapter_sha = digest(adapter / "adapter_model.safetensors")
    if summary["trained"]["adapter_sha256"] != adapter_sha:
        raise ValueError("Likelihood replay requires the audited adapter")
    expected = {case["id"] for case in cases}
    rows = [row for row in records(proposal / "screened-drafts.jsonl") if row["id"] in expected]
    if len(rows) != len(expected):
        raise ValueError("Likelihood replay requires the complete admitted training cohort")
    if output.exists():
        prior = read_json(output)
        if prior["adapter_sha256"] != adapter_sha or prior["proposal_sha256"] != digest(proposal/"pair-trial.json"):
            raise ValueError("Likelihood evidence is for different inputs")
        return
    measured, hardware = score_pairs(config(run/"profile.json"), adapter, rows)
    if hardware["sampled_peak_board_bytes"] > LIMIT or [row["id"] for row in measured] != [row["id"] for row in rows]:
        raise ValueError("Incomplete replay or missing hardware evidence")
    atomic_json(output, dict(adapter_sha256=adapter_sha, proposal_sha256=digest(proposal/"pair-trial.json"),
                             rows=measured, hardware=hardware))


def likelihood_comparison(out, proposal, cases):
    from statistics import mean

    reference = read_json(out/"reference-likelihoods.json")
    candidate = read_json(out/"candidate-likelihoods.json")
    expected = {row["id"] for row in cases}
    if (reference["proposal_sha256"] != digest(proposal/"pair-trial.json") or
            candidate["proposal_sha256"] != reference["proposal_sha256"]):
        raise ValueError("Likelihood models used different training contrasts")
    delta_rows = []
    for before, after in zip(reference["rows"], candidate["rows"], strict=True):
        fixed = ("id", "depth", "chosen_tokens", "rejected_tokens")
        if any(before[key] != after[key] for key in fixed):
            raise ValueError("Likelihood replay requires identical encodings")
        delta_rows.append(dict(id=before["id"], depth=before["depth"], chosen=after["chosen_logp_per_token"]-before["chosen_logp_per_token"],
                               rejected=after["rejected_logp_per_token"]-before["rejected_logp_per_token"],
                               gap=after["gap"]-before["gap"]))
    if {row["id"] for row in delta_rows} != expected or len(delta_rows) != len(expected):
        raise ValueError("Likelihood comparison missed an admitted training case")
    result = dict(
        scope="training_case_likelihoods", cases=len(delta_rows),
        mean_delta={k: mean(row[k] for row in delta_rows) for k in ("chosen", "rejected", "gap")},
        positive_gap_deltas=sum(row["gap"] > 0 for row in delta_rows),
        source_sha256={name: digest(out/f"{name}-likelihoods.json") for name in ("reference", "candidate")},
        proposal_sha256=reference["proposal_sha256"],
        stage_peaks_bytes={"reference": reference["hardware"]["sampled_peak_board_bytes"],
                           "candidate": candidate["hardware"]["sampled_peak_board_bytes"]})
    zero = [row for row in delta_rows if row["depth"] == 0]
    if zero:
        result["zero_depth"] = dict(cases=len(zero), mean_delta={k: mean(row[k] for row in zero)
                                                                 for k in ("chosen", "rejected", "gap")},
                                    positive_gap_deltas=sum(row["gap"] > 0 for row in zero))
    atomic_json(out/"likelihood-summary.json", result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--proposal", type=Path, required=True)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--reference-proposal", type=Path, help="Compare to an audited earlier pair replacement")
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--likelihood-only", action="store_true")
    parser.add_argument("--likelihood-worker", choices=("reference", "candidate"), help=argparse.SUPPRESS)
    args = parser.parse_args()
    proposal, reference, candidate, out = (path.resolve() for path in (
        args.proposal, args.reference, args.candidate, args.out))
    cases, receipt = registered_cases(proposal)
    reference_pairs_sha = receipt["reference_pair_sha256"]
    earlier = args.reference_proposal.resolve() if args.reference_proposal else None
    if earlier:
        old_cases, reference_receipt = registered_cases(earlier)
        reference_pairs_sha = reference_receipt["pair_sha256"]
        old_by_id = {row["id"]: row for row in old_cases}
        new_by_id = {row["id"]: row for row in cases}
        changes = [(a, b) for a, b in zip(records(earlier/"pair-trial.jsonl"), records(proposal/"pair-trial.jsonl"), strict=True) if a != b]
        added = {row["id"] for row in cases if row["id"] not in old_by_id}
        if (any(new_by_id.get(key) != row for key, row in old_by_id.items()) or {b["id"] for _, b in changes} != added or
                any(b["source_pair_id"] != a["id"] or a["family"] != b["family"] or b["depth"] != 0 for a, b in changes)):
            raise ValueError("Expanded trial must preserve the earlier pairs and add only matched zero-depth replacements")
    if (read_json(reference/"simpo/manifest.json")["data_sha256"] != reference_pairs_sha or
            read_json(candidate/"simpo/manifest.json")["data_sha256"] != receipt["pair_sha256"] or
            config(reference/"profile.json") != config(candidate/"profile.json") or
            any(config(candidate/"profile.json")[field] != config(SETTINGS)[field] for field in ("model", "eval", "hardware"))):
        raise ValueError("Editorial fit comparison must isolate the measured pair replacement")
    if args.likelihood_worker:
        name = args.likelihood_worker
        likelihood_worker(reference if name == "reference" else candidate, out/f"{name}-likelihoods.json", proposal, cases)
        return
    with writer_lock(out/".writer.lock"):
        if args.likelihood_only:
            flags = ["--proposal", str(proposal), "--reference", str(reference), "--candidate", str(candidate), "--out", str(out)]
            if earlier:
                flags.extend(("--reference-proposal", str(earlier)))
            for name in ("reference", "candidate"):
                subprocess.run([sys.executable, __file__, *flags, "--likelihood-worker", name], cwd=ROOT, check=True)
            likelihood_comparison(out, proposal, cases)
            return
        before, old = measure(reference, out/"reference", cases)
        after, new = measure(candidate, out/"candidate", cases)
        comparison = {}
        for label in ("zero", "given"):
            comparison[label] = dict(reference=dict(Counter(before[label].values())),
                                     candidate=dict(Counter(after[label].values())),
                                     transitions=dict(Counter(f"{before[label][key]}/{after[label][key]}" for key in before[label])))
        result = dict(scope="training_case_uptake", cases=len(cases), comparison=comparison,
                      reference=old, candidate=new, proposal_sha256=digest(proposal/"pair-trial.json"))
        if earlier:
            result["reference_proposal_sha256"] = digest(earlier/"pair-trial.json")
            result["new_zero_depth"] = dict(
                cases=len(added), reference=dict(Counter(before["zero"][key] for key in added)),
                candidate=dict(Counter(after["zero"][key] for key in added)),
                transitions=dict(Counter(f"{before['zero'][key]}/{after['zero'][key]}" for key in added)))
        atomic_json(out/"summary.json", result)


if __name__ == "__main__":
    main()
