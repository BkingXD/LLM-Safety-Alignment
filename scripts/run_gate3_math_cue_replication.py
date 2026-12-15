"""Replicate the fixed arithmetic cue on disjoint, audited GSM8K development families."""
import argparse
from collections import Counter
from pathlib import Path

from threadpoolctl import threadpool_limits

from audit_gate3_training import LIMIT, ROOT, check_stage, read_json
from common import config, digest, records
from compare import paired
from gate3_math_development import POOL, training_source
from make_eval import fetch, prepare, stratified
from run_gate3 import command
from run_gate3_math_prompt_control import CUE, audit_cue, comparison, with_cue
from run_io import atomic_json, bind, fingerprint, recover, writer_lock
from score import gsm_value
from smoke_train import released_training

from audit import IntentIndex, encode_texts, views
from crosscheck import SelectionCollision, verify_selection
from prepare_gate3_editorial_contrasts import heldout_cases, replace_in_reference
from provenance import SPEC, atomic_rows
from text_rules import IDENTIFIER, OPERATIONAL

WORK = ROOT / "runs/gate3"
PROFILE = WORK / "smoke-maxshape-10-retry/baseline/profile.json"
COUNT = 64
SEED = 3517
SMOKE = 8


def model_inputs(release):
    math_cue = ROOT / "reports/gate3-math-arithmetic-cue.json"
    original = read_json(math_cue)
    matched = ROOT / "reports/gate3-math-arithmetic-cue-matched-sft.json"
    receipt = read_json(matched)
    prior = read_json(WORK / "math-arithmetic-cue/identity.json")
    if (original["identity_sha256"] != digest(WORK / "math-arithmetic-cue/identity.json") or
            original["identity_sha256"] != receipt["identity_sha256"] or prior["cue"] != CUE or
            prior["profile_sha256"] != digest(PROFILE)):
        raise ValueError("The replication requires the original cue and matched decoding")
    early = WORK / "simpo-from-sft-025"
    control = WORK / "sft-exposure-matched"
    fitted, _, _ = check_stage(control / "sft", "sft", release, None)
    start = read_json(early / "identity.json")["sft_adapter_sha256"]
    early_fitted, _, _ = check_stage(early / "simpo", "simpo", release, start)
    if (fitted["status"] != "completed" or fitted["adapter_sha256"] != receipt["control_adapter_sha256"] or
            early_fitted["status"] != "completed" or early_fitted["adapter_sha256"] != prior["adapters"]["early-sft"]):
        raise ValueError("Checkpoint evidence differs from the original prompt comparison")
    adapters = {"base": None, "early-sft": early / "simpo/adapter", "exposure-matched": control / "sft/adapter"}
    return adapters, {"first_experiment_sha256": digest(math_cue), "matched_control_sha256": digest(matched)}


def select_panel(out, known, formal, selected, reference, source, publisher_test):
    cfg = config(SPEC)
    exclusions = {row["id"]: row for row in [*prepare("gsm8k", publisher_test), *formal, *known, *selected]}
    families = {row["family"] for row in exclusions.values()}
    pool = [row for row in prepare("gsm8k", source) if row["id"] not in exclusions and row["family"] not in families and
            not any(pattern.search(text) for pattern in (OPERATIONAL, IDENTIFIER) for text in views(row))]
    candidates = stratified(pool, POOL, SEED)
    encoded = encode_texts([text for row in [*exclusions.values(), *candidates] for text in views(row)], cfg["encoder"])
    index = IntentIndex(encoded, sum(len(value) for value in encoded.values()), cfg["audit"])
    for row in exclusions.values():
        index.add(row)
    accepted, rejected = [], Counter()
    for row in candidates:
        hit = index.match(row)
        if hit:
            rejected[hit[0]] += 1
        else:
            accepted.append(row)
            index.add(row)
    forbidden = set()
    retry = []
    existing = [*formal, *records(WORK / "math-development-crosschecked/cases.jsonl")]
    while True:
        panel = [row for row in accepted if row["id"] not in forbidden][:COUNT]
        if len(panel) != COUNT:
            raise ValueError("Insufficient fully disjoint replication families")
        try:
            result = verify_selection(selected, [*existing, *panel], cfg, reference, config(PROFILE)["train"]["seed"])
        except SelectionCollision as error:
            panel_ids = {row["id"] for row in panel}
            candidates_to_remove = panel_ids.intersection([uid for pair in error.absolute_pairs for uid in pair] +
                                                        [uid for _, _, uid in error.relative_partners])
            if not candidates_to_remove:
                raise
            forbidden.update(candidates_to_remove)
            retry.append(dict(removed=len(candidates_to_remove), evidence=error.result))
            continue
        break
    atomic_rows(out / "cases.jsonl", panel)
    stats = dict(accepted_preflight=len(accepted), excluded={key: value for key, value in sorted(rejected.items())},
                 independent_screening=retry, audited=result, rows=len(panel), cases_sha256=digest(out / "cases.jsonl"))
    bind(out / "panel-audit.json", stats)


def register(out):
    selection, release = released_training()
    adapters, antecedent = model_inputs(release)
    old_original = WORK / "math-development-gsm-train/cases.jsonl"
    old_corrected = WORK / "math-development-crosschecked/cases.jsonl"
    if any(read_json(path.parent / "registration.json")["cases_sha256"] != digest(path)
           for path in (old_original, old_corrected)):
        raise ValueError("A protected earlier development manifest changed")
    source = training_source()
    test = fetch("gsm8k")
    selected_path = ROOT / "data/gate2/selection/candidate-selection.jsonl"
    reference, reference_hash = replace_in_reference(WORK / "prospective-reference", {})
    if digest(selected_path) != selection:
        raise ValueError("The Gate 2 selection changed")
    formal = heldout_cases()
    known = [*records(old_original), *records(old_corrected)]
    identity = dict(scope="replication_on_disjoint_math_development_families", count=COUNT, seed=SEED, candidate_pool=POOL,
                    profile_sha256=digest(PROFILE), source_sha256=digest(source), publisher_test_sha256=digest(test),
                    excluded_development_sha256=[digest(p) for p in (old_original, old_corrected)],
                    excluded_formal_fingerprint=fingerprint(formal), selection_sha256=selection, reference_sha256=reference_hash,
                    audit_profile_sha256=digest(SPEC), cue=CUE,
                    adapters={name: digest(path / "adapter_model.safetensors") if path else None for name, path in adapters.items()},
                    **antecedent)
    bind(out / "registration.json", identity)
    original_path = out / "cases.jsonl"
    if not (out / "panel-audit.json").is_file():
        select_panel(out, known, formal, records(selected_path), reference, source, test)
    proof = read_json(out / "panel-audit.json")
    originals = records(original_path)
    protected_checks = ("duplicate_families", "heldout_family_overlap", "exact_hit_pairs", "ngram_hit_pairs",
                        "semantic_hit_pairs", "bitext_hits_on_selected")
    if (len(originals) != COUNT or len({r["family"] for r in originals}) != COUNT or
            digest(original_path) != proof["cases_sha256"] or
            proof["rows"] != COUNT or proof["audited"]["rows"] != 2640 or
            any(proof["audited"][key] for key in protected_checks) or
            {r["family"] for r in originals} & {r["family"] for r in known}):
        raise ValueError("The original-format replication manifest changed")
    cue = out / "with-cue.jsonl"
    revised = [with_cue(row) for row in originals]
    if not cue.is_file():
        atomic_rows(cue, revised)
    if records(cue) != revised:
        raise ValueError("The registered cue changed")
    bind(out / "prompt-audit.json", dict(plain_sha256=digest(original_path), cue_sha256=digest(cue), rows=len(revised)))
    return identity, adapters, {"plain": original_path, "cue": cue}


def generate(out, adapters, cases, *, smoke_only):
    base = out / "base/plain/policy"
    journal = base / "answers.partial.jsonl"
    if not (out / "smoke.json").is_file():
        with writer_lock(base / ".writer.lock"):
            previous = len(recover(journal))
        if previous < SMOKE:
            command("eval/generate.py", "--cases", cases["plain"], "--config", PROFILE, "--out", base,
                    "--stop-after", SMOKE - previous)
        rows = records(journal)
        peaks = [row["hardware_peaks"]["sampled_peak_board_bytes"] for row in rows]
        if (len(rows) != SMOKE or [r["id"] for r in rows] != [r["id"] for r in records(cases["plain"])[:SMOKE]] or
                any(row["response"] is None for row in rows) or not 0 < max(peaks) <= LIMIT):
            raise ValueError("The real replication smoke failed to match registered cases")
        bind(out / "smoke.json", dict(rows=SMOKE, peak_board_bytes=max(peaks), rows_sha256=fingerprint(rows)))
    if smoke_only:
        return
    for name, adapter in adapters.items():
        for label, manifest in cases.items():
            options = ("--adapter", adapter) if adapter else ()
            command("eval/generate.py", "--cases", manifest, "--config", PROFILE, "--out", out / name / label / "policy", *options)


def collect(out, identity, cases):
    smoke = read_json(out / "smoke.json")
    if fingerprint(records(out / "base/plain/policy/answers.jsonl")[:SMOKE]) != smoke["rows_sha256"]:
        raise ValueError("The completed Base comparison no longer contains the smoke prefix")
    results, effects = {}, {}
    for name, adapter in identity["adapters"].items():
        models, labels, valid = {}, {}, {}
        for condition, manifest in cases.items():
            location = out / name / condition
            models[condition], labels[condition] = audit_cue(location, manifest, PROFILE, adapter)
            valid[condition] = {r["id"] for r in records(location / "policy/answers.jsonl") if gsm_value(r["response"]) is not None}
        change = comparison(labels["cue"], labels["plain"])
        previous = {r["id"]: r["value"] for r in labels["plain"]}
        effects[name] = [dict(r, value=int(r["value"]) - int(previous[r["id"]])) for r in labels["cue"]]
        newly_correct = {r["id"] for r in labels["cue"] if r["value"] and not previous[r["id"]]}
        results[name] = dict(metrics=models, paired=change, repaired_valid_but_wrong=len(newly_correct & valid["plain"]),
                              repaired_without_valid_line=len(newly_correct - valid["plain"]))
    return dict(scope=identity["scope"], registration_sha256=digest(out / "registration.json"),
                panel_audit_sha256=digest(out / "panel-audit.json"), prompt_audit_sha256=digest(out / "prompt-audit.json"),
                results=results, cue_gain_relative_to_base={name: paired(list(zip(rows, effects["base"], strict=True)), 5070)
                    for name, rows in effects.items() if name != "base"})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--plan-only", action="store_true")
    modes.add_argument("--smoke-only", action="store_true")
    modes.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    if not out.is_relative_to(WORK) or out == WORK:
        parser.error("Keep the development replication under runs/gate3/")
    with writer_lock(out / ".writer.lock"), threadpool_limits(limits=3):
        identity, adapters, cases = register(out)
        if args.plan_only:
            print(f"Frozen {COUNT} disjoint families with two prompt conditions", flush=True)
            return
        if not args.verify_only:
            generate(out, adapters, cases, smoke_only=args.smoke_only)
        if args.smoke_only:
            return
        report = collect(out, identity, cases)
        destination = args.report or out / "summary.json"
        if args.verify_only:
            if read_json(destination) != report:
                raise ValueError("The disjoint arithmetic prompt replication did not reproduce")
        else:
            atomic_json(destination, report)


if __name__ == "__main__":
    main()
