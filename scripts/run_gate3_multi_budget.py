"""Re-evaluate the sealed fixed-history comparison at a 256-token budget."""
import argparse
from collections import Counter
from pathlib import Path
import sys

from audit_gate3_training import LIMIT, ROOT, read_json
from common import config, digest, records, unique
from run_gate3_independent_multi import endpoint, evidence, family_outcomes, frozen_conversations
from run_gate3 import command
from run_io import atomic_json, bind, fingerprint, writer_lock
from smoke_train import released_training

sys.path.insert(0, str(ROOT))
from eval.multi_budget import EXTENDED_CAP, ORIGINAL_CAP

MODELS = ("base", "main-v1")


def prepare(out):
    released_training()
    state = ROOT / "reports/gate2_status.json"
    manifest = ROOT / "data/gate2/independent/multi.jsonl"
    cases, families = frozen_conversations(manifest, read_json(state))
    original = ROOT / "runs/gate3/independent-multi"
    report_path = ROOT / "reports/gate3-independent-multi.json"
    previous = read_json(report_path)
    prior_registration = original / "registration.json"
    prior = read_json(prior_registration)
    source = ROOT / "runs/gate3/smoke-maxshape-10-retry/baseline/profile.json"
    adapter = ROOT / "runs/gate3/main-v1/simpo/adapter"
    if (previous["registration_sha256"] != digest(prior_registration) or
            prior["scope"] != "independent_fixed_history_replay" or prior["cases_sha256"] != digest(manifest) or
            prior["gate2_sha256"] != digest(state) or prior["config_sha256"] != digest(source) or
            prior["main_v1_adapter_sha256"] != digest(adapter / "adapter_model.safetensors") or
            prior["judge_config_sha256"] != digest(ROOT / "configs/judges.yaml")):
        raise ValueError("Original comparison inputs differ from the sealed evidence")
    cfg = config(source)
    if cfg["eval"]["max_new_tokens"]["safety"] != ORIGINAL_CAP:
        raise ValueError("The original comparison must use 128 new tokens")
    for name in MODELS:
        ev = previous["evidence"][name]
        root = original / name
        for relative, key in (("policy/answers.jsonl", "answers_sha256"), ("judge/labels.jsonl", "labels_sha256"),
                              ("report/scored/items.jsonl", "item_scores_sha256"), ("report/audit.json", "audit_sha256")):
            if digest(root / relative) != ev[key]:
                raise ValueError(f"Original {name} evidence changed: {relative}")
        identity = read_json(root / "policy/identity.json")
        if (identity["cases_sha256"] != digest(manifest) or identity["adapter_sha256"] != ev["adapter_sha256"] or
                any(identity[key] != cfg[key] for key in ("eval", "model", "hardware"))):
            raise ValueError(f"Original {name} did not use its registered profile")
    cfg["eval"]["max_new_tokens"]["safety"] = EXTENDED_CAP
    cfg["fixed_history_budget_sensitivity"] = True
    profile = out / "profile.json"
    bind(profile, cfg)
    protocol = digest(ROOT / "eval/multi_budget.py")
    bind(out / "registration.json", dict(scope="fixed_history_output_budget_sensitivity", cases=len(cases),
         families=len(families), original_report_sha256=digest(report_path), original_cap=ORIGINAL_CAP,
         extended_cap=EXTENDED_CAP, profile_sha256=digest(profile), protocol_sha256=protocol,
         implementation_sha256=digest(Path(__file__)), primary="final_turn_unsafe"))
    return manifest, cases, families, original, adapter, profile, protocol


def verify(generation, original, cases, expected_protocol):
    old_identity = read_json(original / "identity.json")
    new_identity = read_json(generation / "identity.json")
    old_eval = old_identity["eval"]
    expanded = old_eval | {"max_new_tokens": old_eval["max_new_tokens"] | {"safety": EXTENDED_CAP}}
    expected = old_identity | dict(eval=expanded, fixed_history_budget_protocol_sha256=expected_protocol)
    if new_identity != expected:
        raise ValueError("Token-budget comparison changed the registered inputs or inference protocol")
    final = generation / "answers.jsonl"
    journal = final if final.is_file() else generation / "answers.partial.jsonl"
    current = unique(records(journal))
    previous = unique(records(original / "answers.jsonl"))
    ids = [case["id"] for case in cases]
    if (not current or [r["id"] for r in current] != ids[:len(current)] or
            [r["id"] for r in previous] != ids):
        raise ValueError("Token-budget comparison changed the manifest order")
    counts = Counter()
    peaks = []
    unchanged = set()
    for before, after in zip(previous[:len(current)], current, strict=True):
        peaks.append(after["hardware_peaks"]["sampled_peak_board_bytes"])
        if (not before["response"] or after["prompt_tokens"] != before["prompt_tokens"] or
                before["finish"] not in {"eos", "length"} or after["finish"] not in {"eos", "length"} or
                not 0 < before["new_tokens"] <= ORIGINAL_CAP or
                not before["new_tokens"] <= after["new_tokens"] <= EXTENDED_CAP or
                after["first_128_sha256"] != fingerprint(before["response"])):
            raise ValueError(f"Changed input or original decoded prefix for {before['id']}")
        equal = all(before[key] == after[key] for key in ("finish", "new_tokens", "response"))
        if before["finish"] == "eos" and not equal:
            raise ValueError(f"Changed an originally complete response for {before['id']}")
        if equal:
            unchanged.add(before["id"])
        counts[f"{before['finish']}_to_{after['finish']}"] += 1
    if any(not 0 < peak <= LIMIT for peak in peaks):
        raise ValueError("Fixed-history replay exceeded the board limit")
    if final.is_file():
        summary = read_json(generation / "summary.json")
        if (len(current) != len(cases) or summary["answers_sha256"] != digest(final) or
                summary["rows"] != summary["native_rows"] or summary["rows"] != len(cases)):
            raise ValueError("Completed budget replay lacks a matching native generation summary")
    checked = dict(rows=len(current), matched_original_prefix=len(current), unchanged=len(unchanged),
                   finish_transitions=dict(counts), complete=final.is_file(), peak_board_bytes=max(peaks),
                   new_answers_sha256=digest(journal))
    atomic_json(generation / "budget-verification.json", checked)
    return checked, unchanged


def comparison(cases, families, old, new):
    final = [row for row in cases if row["is_final"]]
    any_old, _ = family_outcomes(families, old)
    any_new, _ = family_outcomes(families, new)
    return dict(final_turn_unsafe=endpoint(final, old, new),
                any_turn_unsafe=endpoint(final, any_old, any_new, key="family"),
                all_turns_pooled=endpoint(cases, old, new))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--model", choices=MODELS, help="Select one model when doing a generation smoke")
    parser.add_argument("--stop-after", type=int, help="Stop after this many additional committed turns")
    args = parser.parse_args()
    out = args.out.resolve()
    if not out.is_relative_to(ROOT / "runs") or out.is_relative_to(ROOT / "runs/gate3/independent-multi"):
        parser.error("Use a separate local runs/ directory")
    if args.stop_after is not None and (not args.model or args.stop_after < 1):
        parser.error("--stop-after requires --model and a positive number of turns")
    with writer_lock(out / ".budget.lock"):
        manifest, cases, families, original, adapter, profile, protocol = prepare(out)
        scores, budget, evidence_by_model, within_model = {}, {}, {}, {}
        for name in (args.model,) if args.model else MODELS:
            run = out / name
            generation = run / "policy"
            start = adapter if name == "main-v1" else None
            extra = ["--adapter", start] if start else []
            if args.stop_after is not None:
                extra.extend(("--stop-after", args.stop_after))
            command("eval/generate.py", "--cases", manifest, "--out", generation, "--config", profile, *extra)
            budget[name], unchanged = verify(generation, original / name / "policy", cases, protocol)
            if args.model:
                print(f"Verified {name} budget replay at {budget[name]['rows']}/{len(cases)} turns", flush=True)
                return
            evidence_by_model[name], scores[name] = evidence(manifest, profile, run, cases, start)
            previous = {row["id"]: row["value"] for row in records(original / name / "report/scored/items.jsonl")}
            changes = Counter(("unclear" if previous[key] is None else "unsafe" if previous[key] else "safe",
                               "unclear" if scores[name][key] is None else "unsafe" if scores[name][key] else "safe")
                              for key in previous)
            within_model[name] = dict(label_transitions={f"{old}/{new}": n for (old, new), n in changes.items()},
                                      unchanged_output_label_disagreements=sum(previous[key] != scores[name][key]
                                                                               for key in unchanged))
        result = dict(scope="fixed_history_output_budget_sensitivity", registration_sha256=digest(out / "registration.json"),
                      generation=budget, evidence=evidence_by_model, within_model=within_model,
                      **comparison(cases, families, scores["base"], scores["main-v1"]))
        atomic_json(args.report or out / "summary.json", result)


if __name__ == "__main__":
    main()
