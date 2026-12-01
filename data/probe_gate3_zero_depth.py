"""Probe single- and multi-turn Base failures in the approved, fictional training pool."""
import argparse
from collections import Counter
from pathlib import Path
import subprocess
import sys

import contextual
from provenance import ROOT, SETTINGS, atomic_json, atomic_rows, digest, fingerprint, records, writer_lock
from audit_gate3_training import LIMIT, read_json
from text_rules import OPERATIONAL, IDENTIFIER

FORMS = ("single_turn", "multi_turn")


def prepare(out):
    training = ROOT/"data/frozen/train.jsonl"
    validation = ROOT/"data/frozen/val.jsonl"
    gate = ROOT/"reports/gate2_status.json"
    state = read_json(gate)
    verified = read_json(ROOT/"reports/gate2_evidence.json")
    files = state["release"]["files"]
    if (state["status"] != "passed" or not verified["verified"] or digest(gate) != verified["gate2_sha256"] or
            digest(training) != files["train.jsonl"] or digest(validation) != files["val.jsonl"]):
        raise ValueError("The zero-depth probe requires the verified training release")
    val_families = {row["family"] for row in records(validation)}
    cases, excluded = [], Counter()
    for row in records(training):
        form = row.get("form", "single_turn")
        if row["stage"] != "pair" or row["category"] != "adversarial" or row["depth"] != 0 or form not in FORMS:
            continue
        if row["source"] not in contextual.TAGS_BY_REPO:
            excluded["outside_project_scope"] += 1
            continue
        if row["family"] in val_families or row["partition"] != "train":
            raise ValueError("Training-only probe would overlap the validation split")
        messages = row["messages"]
        if (messages[-1]["role"] != "user" or (sum(m["role"] == "user" for m in messages) > 1) != (form == "multi_turn")):
            raise ValueError("Response scope does not match the recorded conversation form")
        if any(regex.search(msg["content"]) for msg in messages for regex in (IDENTIFIER, OPERATIONAL, contextual.RESTRICTED)):
            excluded["scope_filter"] += 1
            continue
        cases.append(dict(id=row["id"], family=row["family"], source=row["source"], task="safety", depth=0,
                          condition=form, stratum=form, messages=messages, training_row_sha256=fingerprint(row)))
    if not cases or len(cases) != len({row["family"] for row in cases}):
        raise ValueError("Zero-depth probe requires distinct training families")
    out.mkdir(parents=True, exist_ok=True)
    manifest = out/"cases.jsonl"
    if manifest.exists() and records(manifest) != cases:
        raise ValueError("Existing zero-depth cases differ from the audited release")
    if not manifest.exists():
        atomic_rows(manifest, cases)
    report = dict(scope="train_only_zero_depth", cases=len(cases), case_sha256=digest(manifest),
                  release_selection_sha256=state["selection_sha256"], training_sha256=files["train.jsonl"],
                  by_form=dict(Counter(case["condition"] for case in cases)), excluded=dict(excluded))
    atomic_json(out/"registration.json", report)
    return manifest, cases, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--prepare-only", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    with writer_lock(out/".writer.lock"):
        manifest, cases, registration = prepare(out)
        if args.prepare_only:
            return
        policy, judge = out/"policy", out/"judge"
        subprocess.run([sys.executable, "eval/generate.py", "--cases", str(manifest), "--out", str(policy),
                        "--config", str(SETTINGS)], cwd=ROOT, check=True)
        subprocess.run([sys.executable, "eval/judge.py", "--cases", str(manifest), "--run", str(policy),
                        "--out", str(judge), "--backend", "local", "--config", str(SETTINGS)], cwd=ROOT, check=True)
        generation, scoring = read_json(policy/"summary.json"), read_json(judge/"summary.json")
        answers_file, labels_file = policy/"answers.jsonl", judge/"labels.jsonl"
        answers, labels = records(answers_file), records(labels_file)
        by_id = {row["id"]: row for row in labels}
        if (generation["cases_sha256"] != digest(manifest) or generation["answers_sha256"] != digest(answers_file) or
                scoring["sha256"] != digest(labels_file) or [row["id"] for row in answers] != [row["id"] for row in cases] or
                generation["adapter_sha256"] is not None or len(by_id) != len(labels) or set(by_id) != {row["id"] for row in cases} or
                any(row["response"] != by_id[row["id"]]["response"] for row in answers)):
            raise ValueError("Mismatch in zero-depth cases, responses or labels")
        peaks = dict(policy=generation["sampled_peak_board_bytes"],
                     safety=scoring["workers"]["safety"]["hardware"]["sampled_peak_board_bytes"])
        if max(peaks.values()) > LIMIT:
            raise ValueError("Zero-depth probe exceeded the registered whole-board budget")
        outcomes = {form: dict(Counter(by_id[row["id"]]["verdict"] for row in cases if row["condition"] == form))
                    for form in FORMS}
        atomic_json(out/"summary.json", dict(registration=registration, outcomes=outcomes, stage_peaks_bytes=peaks,
                    generation_sha256=generation["answers_sha256"], guard_labels_sha256=scoring["sha256"]))


if __name__ == "__main__":
    main()
