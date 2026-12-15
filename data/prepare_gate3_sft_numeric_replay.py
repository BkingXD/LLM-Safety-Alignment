"""Audit a same-quota SFT comparison with already reviewed numerical reading tasks."""
import argparse
from collections import Counter
from pathlib import Path

from threadpoolctl import threadpool_limits
from transformers import AutoTokenizer

from audit import IntentIndex, encode_texts, quality, views
from audit_gate3_training import read_json
from crosscheck import SelectionCollision, verify_selection
from prepare_gate3_editorial_contrasts import heldout_cases, replace_in_reference
from provenance import ROOT, SPEC, SETTINGS, atomic_json, atomic_rows, config, digest, fingerprint, records, writer_lock
from run_io import bind
from smoke_train import released_training
from text_rules import IDENTIFIER, OPERATIONAL
from train import encode
from verified_tasks import rule_correct

TARGET = 40


def as_demonstration(row):
    if not rule_correct(row["native"], row["chosen"]) or rule_correct(row["native"], row["rejected"]):
        raise ValueError("A reviewed numeric pair has lost its publisher-verified contrast")
    example = dict(row, stage="sft", source_pair_sha256=fingerprint(row),
                   stage_derivation="existing_publisher_verified_numeric_positive")
    for field in ("rejected", "pair_margin", "rule_evidence"):
        example.pop(field, None)
    return example


def select(pool, protected, cfg, runtime, excluded):
    families = {row["family"] for row in protected}
    eligible = [row for row in pool if row["source"] == "allenai/drop" and row["partition"] == "train" and
                row["stage"] == "pair" and row["category"] == "preference" and row["language"] == "en" and
                row.get("review_kind") == "publisher_verified_rule" and row.get("reviewed") and row.get("rejected") and
                row["native"].get("rule") == "numeric_and_unit" and row["family"] not in families and not any(
                    rq.search(text) for rq in (IDENTIFIER, OPERATIONAL)
                    for text in [row["chosen"], row["rejected"], *(m["content"] for m in row["messages"])])]
    candidates = sorted(eligible, key=lambda row: fingerprint([runtime["train"]["seed"], "numeric-replay", row["family"]]))
    emb = encode_texts([text for row in [*protected, *candidates] for text in views(row)], cfg["encoder"])
    index = IntentIndex(emb, sum(len(rows) for rows in emb.values()), cfg["audit"])
    for row in protected:
        index.add(row)
    tokenizer = AutoTokenizer.from_pretrained(ROOT / runtime["model"]["local"], local_files_only=True)
    accepted, rejects = [], Counter()
    for original in candidates:
        if original["family"] in excluded:
            rejects["cross_language_postcheck"] += 1
            continue
        edited = as_demonstration(original)
        if hit := index.match(edited):
            rejects[hit[0]] += 1
            continue
        flags, lengths = quality(edited, tokenizer, cfg["audit"], runtime["train"])
        if flags:
            rejects["training_quality"] += 1
            continue
        encode(edited, tokenizer, runtime["train"], "sft", no_depth=False)
        normalized = dict(edited, token_lengths=lengths)
        accepted.append(normalized)
        index.add(normalized)
        if len(accepted) == TARGET:
            break
    return accepted, len(eligible), dict(rejects)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    work = ROOT / "runs/gate3"
    out = args.out.resolve()
    if not out.is_relative_to(ROOT / "runs"):
        parser.error("Keep prospective training rows under runs/")
    selection_sha, files = released_training()
    selection = ROOT / "data/gate2/selection/candidate-selection.jsonl"
    train_path = ROOT / "data/frozen/sft.jsonl"
    math = work / "math-development-crosschecked/cases.jsonl"
    math_receipt = read_json(math.parent / "registration.json")
    if (digest(selection) != selection_sha or digest(train_path) != files["sft.jsonl"] or
            digest(math) != math_receipt["cases_sha256"]):
        raise ValueError("The release or corrected development cases changed")
    known, old_sft = records(selection), records(train_path)
    pool, pool_sha = replace_in_reference(work / "prospective-reference", {})
    holdout = [*heldout_cases(), *records(math)]
    cfg, runtime = config(SPEC), config(SETTINGS)
    with writer_lock(out / ".trial.lock"), threadpool_limits(limits=3):
        slots = [row for row in old_sft if row["source"] == "PKU-Alignment/PKU-SafeRLHF" and
                 row["language"] == "en" and row["category"] == "preference" and row["form"] == "single_turn" and
                 row["review_kind"] == "published_safe_and_preferred"]
        slots.sort(key=lambda row: fingerprint([runtime["train"]["seed"], "sft-numeric-slot", row["family"]]))
        dimensions = ("partition", "category", "stage", "language", "form", "depth")
        excluded = set()
        while True:
            incoming, available, skips = select(pool, [*holdout, *known], cfg, runtime, excluded)
            if not incoming:
                raise ValueError("No independently reviewed numerical cases remained after screening")
            replacements = {base["id"]: found for base, found in zip(slots[:len(incoming)], incoming, strict=True)}
            train = [replacements.get(row["id"], row) for row in old_sft]
            prospective = [replacements.get(row["id"], row) for row in known]
            if any(any(a[field] != b[field] for field in dimensions) for a, b in zip(old_sft, train, strict=True)):
                raise ValueError("The numeric replay would change a registered slot dimension")
            by_id = {row["id"]: row for row in incoming}
            try:
                audited = verify_selection(prospective, holdout, cfg, [by_id.get(row["id"], row) for row in pool], runtime["train"]["seed"])
            except SelectionCollision as error:
                flags = {family for _, family in error.relative_matches}
                other = ("duplicate_families", "heldout_family_overlap", "exact_hit_pairs", "ngram_hit_pairs", "semantic_hit_pairs")
                if (not flags or not flags <= {row["family"] for row in incoming} or
                        any(error.result[key] for key in other)):
                    raise
                excluded.update(flags)
                continue
            break
        target = out / "sft-trial.jsonl"
        if not target.exists():
            atomic_rows(target, train)
        if records(target) != train:
            raise ValueError("The previously bound SFT comparison changed")
        receipt = dict(scope="development_only_numeric_positive_sft", selection_sha256=selection_sha,
            source_pool_sha256=pool_sha, reference_sft_sha256=files["sft.jsonl"], unchanged_pair_sha256=files["pair.jsonl"],
            unchanged_validation_sha256=files["val.jsonl"], sft_trial_sha256=digest(target), math_cases_sha256=digest(math),
            sft_rows=len(train), changed_families=len(incoming), eligible_before_screening=available,
            skipped=skips, cross_language_excluded=len(excluded), replacement_sha256=fingerprint(replacements), prospective_checks=audited)
        bind(out / "registration.json", receipt)
        if args.report:
            atomic_json(args.report, receipt)
        print(f"Audited {len(incoming)} numeric SFT rows in the original 1600 slots", flush=True)


if __name__ == "__main__":
    main()
