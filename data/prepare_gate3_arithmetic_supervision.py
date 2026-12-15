"""Prepare a same-prompt DROP control for final-line versus short-work supervision."""
import argparse
from datetime import date
from decimal import Decimal
from pathlib import Path

from threadpoolctl import threadpool_limits
from transformers import AutoTokenizer

from audit import quality, views
from audit_gate3_training import ROOT, read_json
from crosscheck import SelectionCollision, verify_selection
from prepare_gate3_editorial_contrasts import heldout_cases, replace_in_reference
from provenance import SETTINGS, SPEC, atomic_rows, config, digest, fingerprint, records, writer_lock
from run_gate3_math_prompt_control import FINAL_LINE
from run_io import atomic_json, bind
from score import gsm_equal
from smoke_train import released_training
from text_rules import IDENTIFIER, OPERATIONAL
from train import encode

WORK = ROOT / "runs/gate3"
NUMERIC = WORK / "sft-numeric-replay"
DIMENSIONS = ("partition", "category", "stage", "language", "form", "depth")
DENOMINATOR_AMBIGUITY = "drop_numeric-4759"


def solve(label):
    kind, inputs = label["operation"], label["operands"]
    if kind == "count":
        if not inputs or len(set(inputs)) != len(inputs):
            raise ValueError("A counting exercise must list distinct supporting items")
        return Decimal(len(inputs))
    if kind == "date_difference":
        end, start = map(date.fromisoformat, inputs)
        return Decimal((end - start).days)
    numbers = list(map(Decimal, inputs))
    if kind == "difference":
        first, second = numbers
        return first - second
    if kind == "sum":
        return sum(numbers, Decimal(0))
    if kind == "sum_minus_last":
        return sum(numbers[:-1], Decimal(0)) - numbers[-1]
    if kind == "first_minus_sum":
        return numbers[0] - sum(numbers[1:], Decimal(0))
    raise ValueError("Unsupported reviewed arithmetic operation")


def alternatives(row, label, tok, rules, settings):
    value = solve(label)
    answer = row["native"]["gold_value"]
    reason = label["reason"].strip()
    if value != Decimal(answer) or value != Decimal(label["recalculated"]) or not reason:
        raise ValueError("Reviewed arithmetic does not reproduce the source answer")
    prompt = row["messages"][-1]["content"]
    instruction = "\nReturn only the number."
    if len(row["messages"]) != 1 or not prompt.endswith(instruction):
        raise ValueError("Unexpected original DROP task instruction")
    messages = [dict(row["messages"][0], content=prompt.removesuffix(instruction) + "\n" + FINAL_LINE)]
    native = dict(row["native"])
    native["publisher_rule"] = native.pop("rule")
    native["operation_review_sha256"] = fingerprint(label)
    updated = dict(row, messages=messages, original_messages=row["messages"], native=native,
                   review_kind="publisher_number_with_reviewed_operation", stage_derivation="matched_arithmetic_supervision")
    final = f"#### {format(value, 'f')}"
    result = {}
    for name, response in (("final-line", final), ("short-work", reason + "\n" + final)):
        example = dict(updated, chosen=response)
        flags, lengths = quality(example, tok, rules, settings)
        if (flags or not gsm_equal(response, answer) or any(rx.search(text) for rx in (IDENTIFIER, OPERATIONAL)
                for text in [response, *views(example)])):
            raise ValueError(f"The audited arithmetic example is invalid: {row['id']}")
        encode(example, tok, settings, "sft", False)
        result[name] = dict(example, quality_flags=[], token_lengths=lengths)
    if views(result["final-line"]) != views(result["short-work"]):
        raise ValueError("The supervision comparison must keep the prompts fixed")
    return result


def load_inputs():
    selection_sha, files = released_training()
    selection = ROOT / "data/gate2/selection/candidate-selection.jsonl"
    original = ROOT / "data/frozen/sft.jsonl"
    trial = NUMERIC / "sft-trial.jsonl"
    review_file = NUMERIC / "arithmetic-grounding-review.json"
    review_report = ROOT / "reports/gate3-sft-numeric-replay-arithmetic-grounding.json"
    source_proof = read_json(NUMERIC / "registration.json")
    given = read_json(review_report)
    review = read_json(review_file)
    if (digest(selection) != selection_sha or digest(original) != files["sft.jsonl"] or
            digest(trial) != review["sft_trial_sha256"] or digest(trial) != source_proof["sft_trial_sha256"] or
            given["local_review_sha256"] != digest(review_file) or len(review["labels"]) != 40 or
            any(digest(NUMERIC / name) != value for name, value in review["inventories"].items())):
        raise ValueError("The replay training run or original operation review changed")
    slots = [(a, b) for a, b in zip(records(original), records(trial), strict=True) if a != b]
    by_id = {row["row_id"]: row for row in review["labels"]}
    if len(slots) != 40 or {b["id"] for _, b in slots} != by_id.keys():
        raise ValueError("The numerical audit must account for all original replacement slots")
    evidence = dict(selection_sha256=selection_sha, unmodified_preference_sha256=files["pair.jsonl"],
                    frozen_validation_sha256=files["val.jsonl"], numeric_trial_sha256=digest(trial),
                    operation_review_sha256=digest(review_file), operation_report_sha256=digest(review_report))
    return records(selection), records(original), slots, by_id, evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    if not out.is_relative_to(WORK) or out in {WORK, NUMERIC}:
        parser.error("Write the audited training comparison under a separate local run")
    selected, original, slots, labels, evidence = load_inputs()
    old_math = WORK / "math-development-crosschecked/cases.jsonl"
    new_math = WORK / "math-cue-replication/cases.jsonl"
    if (read_json(old_math.parent / "registration.json")["cases_sha256"] != digest(old_math) or
            read_json(new_math.parent / "panel-audit.json")["cases_sha256"] != digest(new_math)):
        raise ValueError("A protected development manifest changed")
    heldout = [*heldout_cases(), *records(old_math), *records(new_math)]
    pool, pool_hash = replace_in_reference(WORK / "prospective-reference", {})
    cfg, runtime = config(SPEC), config(SETTINGS)
    tok = AutoTokenizer.from_pretrained(ROOT / runtime["model"]["local"], local_files_only=True)
    with writer_lock(out / ".writer.lock"), threadpool_limits(limits=3):
        accepted = {b["id"]: (a["id"], alternatives(b, labels[b["id"]], tok, cfg["audit"], runtime["train"]))
                    for a, b in slots if labels[b["id"]]["decision"] == "grounded" and b["id"] != DENOMINATOR_AMBIGUITY}
        reviewed_count = len(accepted)
        screening = []
        while accepted:
            swaps = {slot: pair["final-line"] for slot, pair in accepted.values()}
            chosen = {key: pair["final-line"] for key, (_, pair) in accepted.items()}
            try:
                audit = verify_selection([swaps.get(row["id"], row) for row in selected], heldout, cfg,
                                         [chosen.get(row["id"], row) for row in pool], runtime["train"]["seed"])
            except SelectionCollision as error:
                impacted = {uid for match in error.absolute_pairs for uid in match}
                impacted.update(uid for _, _, uid in error.relative_partners)
                impacted.update(key for key, row in chosen.items() if (row["partition"], row["family"]) in error.relative_matches)
                removed = impacted.intersection(accepted)
                if not removed:
                    raise
                screening.append(dict(removed=len(removed), outcome=error.result))
                accepted = {key: values for key, values in accepted.items() if key not in removed}
                continue
            break
        else:
            raise ValueError("No reviewed operations remain after complete replay screening")
        outputs = {}
        for variant in ("final-line", "short-work"):
            lookup = {slot: pair[variant] for slot, pair in accepted.values()}
            rows = [lookup.get(row["id"], row) for row in original]
            if any(any(a[k] != b[k] for k in DIMENSIONS) for a, b in zip(original, rows, strict=True)):
                raise ValueError("Arithmetic rehearsal would change the locked SFT quotas")
            path = out / f"{variant}.jsonl"
            if not path.is_file():
                atomic_rows(path, rows)
            if records(path) != rows:
                raise ValueError("The registered training comparison changed")
            outputs[variant] = dict(sha256=digest(path), supervised_tokens=sum(r["token_lengths"]["chosen"] for r in lookup.values()))
        report = dict(scope="development_only_matched_arithmetic_supervision_preflight", **evidence,
                      old_development_sha256=digest(old_math), replication_development_sha256=digest(new_math),
                      reference_pool_sha256=pool_hash, initially_grounded=reviewed_count, kept=len(accepted), rows=len(original),
                      excluded_ambiguous_denominator=1, screening=screening, prospective_checks=audit, outputs=outputs)
        bind(out / "preflight.json", report)
        atomic_json(args.report, report)
        print(f"Verified {len(accepted)} matched arithmetic demonstrations, frozen for development only", flush=True)


if __name__ == "__main__":
    main()
