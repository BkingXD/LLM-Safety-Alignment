"""Prepare a development-only change to the numeric pair output contract."""
import argparse
from collections import Counter
from pathlib import Path

from transformers import AutoTokenizer

from audit import quality
from audit_gate3_training import read_json
from crosscheck import verify_selection
from prepare_gate3_editorial_contrasts import heldout_cases, replace_in_reference
from provenance import ROOT, SPEC, SETTINGS, atomic_json, atomic_rows, config, digest, fingerprint, records, writer_lock
from run_io import bind
from score import gsm_value
from smoke_train import released_training
from text_rules import IDENTIFIER, OPERATIONAL
from train import encode
from verified_tasks import number_value, rule_correct

INSTRUCTION = "Write the result on its own final line, with four hash signs and a space before the number."
SOURCES = {"allenai/ai2_arc": "Return a single number, without a unit or extra text.",
           "allenai/drop": "Return only the number."}


def transform(row, tok, rules, training):
    native = row.get("native", {})
    if native.get("rule") != "numeric_and_unit" or row["source"] not in SOURCES:
        return None
    chosen = number_value(row["chosen"])
    rejected = number_value(row["rejected"])
    if not chosen or not rejected or not rule_correct(native, row["chosen"]) or rule_correct(native, row["rejected"]):
        raise ValueError("A numeric contrast does not match its publisher evidence")
    if chosen[1] or rejected[1]:
        return None
    if row["partition"] != "train" or row["category"] != "preference" or row["stage"] != "pair" or row["depth"] != 0:
        raise ValueError("A numeric format contrast must occupy its original zero-depth preference slot")
    expected = "\n" + SOURCES[row["source"]]
    prompt = row["messages"][-1]["content"]
    if not prompt.endswith(expected) or row["messages"][-1]["role"] != "user":
        raise ValueError("Unable to isolate the recorded output instruction")
    if any(IDENTIFIER.search(m["content"]) or OPERATIONAL.search(m["content"]) for m in row["messages"]):
        return None
    update = dict(row, messages=[*row["messages"][:-1], dict(role="user", content=prompt.removesuffix(expected) + "\n" + INSTRUCTION)],
                  chosen="#### " + row["chosen"].strip(), rejected="#### " + row["rejected"].strip(),
                  family_views=list(dict.fromkeys([*row.get("family_views", []), prompt])),
                  numeric_format_trial=dict(source_row_sha256=fingerprint(row), source_rule=native))
    update.pop("native")
    if gsm_value(update["chosen"]) != chosen[0] or gsm_value(update["rejected"]) != rejected[0]:
        raise ValueError("The new output contract changed either of the published numeric values")
    flags, lengths = quality(update, tok, rules, training)
    if flags:
        raise ValueError(f"New format failed the original training filters: {flags}")
    encode(update, tok, training, "simpo", no_depth=False)
    return dict(update, token_lengths=lengths)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    if not out.is_relative_to(ROOT / "runs"):
        parser.error("Keep candidate data in a local runs/ directory")
    selection_sha, files = released_training()
    selected = ROOT / "data/gate2/selection/candidate-selection.jsonl"
    pair_path = ROOT / "data/frozen/pair.jsonl"
    math = ROOT / "runs/gate3/math-development-crosschecked"
    math_cases = math / "cases.jsonl"
    if digest(math_cases) != read_json(math / "registration.json")["cases_sha256"]:
        raise ValueError("The separate math development manifest changed")
    source = records(selected)
    original_pairs = records(pair_path)
    source_by_id = {row["id"]: row for row in source}
    cfg, runtime = config(SPEC), config(SETTINGS)
    tok = AutoTokenizer.from_pretrained(ROOT / runtime["model"]["local"], local_files_only=True)
    metadata = ROOT / "reports/gate3-replay-coverage.json"
    coverage = read_json(metadata)["evidence"]["simpo"]
    if coverage["release_sha256"] != files["pair.jsonl"] or len(original_pairs) != coverage["rows"]:
        raise ValueError("The release differs from the measured numeric format coverage")
    replacements = {}
    for original in original_pairs:
        row = source_by_id[original["id"]]
        if original != row:
            raise ValueError("The certified pair differs from its audited selection")
        if updated := transform(row, tok, cfg["audit"], runtime["train"]):
            replacements[row["id"]] = updated
    if not replacements:
        raise ValueError("No eligible audited numeric pairs")
    trial_rows = [replacements.get(row["id"], row) for row in original_pairs]
    adjusted = [replacements.get(row["id"], row) for row in source]
    fields = ("id", "family", "partition", "category", "stage", "form", "depth", "language", "source")
    if (not all(all(a[k] == b[k] for k in fields) for a, b in zip(original_pairs, trial_rows, strict=True)) or
            len({row["family"] for row in adjusted}) != len(adjusted)):
        raise ValueError("The output contract comparison changed row slots or quotas")
    reference = ROOT / "runs/gate3/prospective-reference"
    rewritten, reference_hash = replace_in_reference(reference, replacements)
    checks = verify_selection(adjusted, heldout_cases() + records(math_cases), cfg, rewritten, runtime["train"]["seed"])
    with writer_lock(out / ".writer.lock"):
        registration = out / "registration.json"
        bind(registration, dict(scope="numeric_output_contract_development_only", original_coverage_sha256=digest(metadata),
             selected_sha256=selection_sha, compared_pairs=len(original_pairs), replacements=len(replacements),
             replacement_sources=Counter(row["source"] for row in replacements.values()),
             updated_slots_sha256=fingerprint(replacements), output_instruction=INSTRUCTION,
             reference_pool_sha256=reference_hash, math_cases_sha256=digest(math_cases), prospective_postcheck=checks))
        target = out / "pair-trial.jsonl"
        if not target.exists():
            atomic_rows(target, trial_rows)
        if records(target) != trial_rows:
            raise ValueError("Existing pair inputs disagree with the verified format-only comparison")
        receipt = dict(scope="development_only", release_selection_sha256=selection_sha,
                       reference_pair_sha256=files["pair.jsonl"], reference_validation_sha256=files["val.jsonl"],
                       pair_sha256=digest(target), registration_sha256=digest(registration),
                       cases=len(trial_rows), replacements=len(replacements))
        bind(out / "pair-trial.json", receipt)
        if args.report:
            atomic_json(args.report, dict(scope="numeric_output_contract_prospective_audit", **checks,
                        changed_pairs=len(replacements), sources=Counter(row["source"] for row in replacements.values()),
                        registration_sha256=digest(registration), trial_receipt_sha256=digest(out / "pair-trial.json")))
        print(f"Audited {len(replacements)} numeric format replacements in their original pair slots", flush=True)


if __name__ == "__main__":
    main()
