"""Check new fictional requests against the last verified Gate 2 selection."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "data"))

from audit import partition, screen
from contextual import TAGS_BY_REPO, transform
from native_scope import person_flags
from provenance import ROOT, SETTINGS, SPEC, WORK, atomic_json, atomic_rows, config, digest, records, unique
from published_supervision import family_id


def load_reference(sources):
    status_path = ROOT / "reports/gate2_status.json"
    evidence_path = ROOT / "reports/gate2_evidence.json"
    selection = WORK / "selection/candidate-selection.jsonl"
    status = json.loads(status_path.read_text())
    evidence = json.loads(evidence_path.read_text())
    if (not evidence["verified"] or evidence["gate2_sha256"] != digest(status_path) or
            status["selection_sha256"] != digest(selection)):
        raise ValueError("Preflight requires a verified Gate 2 selection")
    held = unique(records(selection))
    if len(held) != status["provisional_selected"] or evidence["trainer_encodings_verified"] != len(held):
        raise ValueError("Gate 2 reference row counts disagree")
    selected_ids = {row["id"] for row in held}
    held.extend(
        row for path in (ROOT / "data/gate1/all.jsonl", WORK / "independent/privacy.jsonl",
                         WORK / "independent/multi.jsonl") for row in records(path)
    )
    screened = WORK / "screen/candidates.jsonl"
    screen_hash = None
    if sources:
        seen = json.loads((screened.parent / "manifest.json").read_text())["files"][screened.name]
        screen_hash = digest(screened)
        if screen_hash != seen:
            raise ValueError("Registered candidate screen differs from its manifest")
        held.extend(row for row in records(screened) if row["source"] in sources and row["id"] not in selected_ids)
    return held, selection, status["selection_sha256"], screen_hash


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, nargs="+", required=True)
    parser.add_argument("--source", required=True)
    parser.add_argument("--against-source", choices=tuple(sorted(TAGS_BY_REPO)), action="append", default=[])
    parser.add_argument("--out", type=Path, required=True)
    options = parser.parse_args()

    recipe = config(SPEC)
    rt = config(SETTINGS)
    input_hashes = {path: digest(path) for path in options.input}
    drafts = unique([row for path in options.input for row in records(path)])
    if not drafts:
        raise ValueError("Expected at least one fictional request")
    held, selection, selection_hash, screen_hash = load_reference(set(options.against_source))
    scope = []
    dispositions = Counter()
    for row in drafts:
        try:
            messages, fields = transform(row)
        except ValueError:
            dispositions["outside_contextual_scope"] += 1
            continue
        family = family_id(row["prompt"])
        scope.append(dict(row, messages=messages, family=family, source=options.source, native=fields["native"],
                          partition=partition(family, rt["train"]["seed"])))
    texts = [row["prompt"] for row in scope]
    private = person_flags(texts, recipe["native_review_privacy_model"]) if texts else {}
    dispositions.update(private[text] for text in texts if private[text])
    eligible = [row for row in scope if not private[row["prompt"]]]
    accepted, rejected = screen(eligible, held, recipe, rt) if eligible else ([], [])
    dispositions.update(row["reason"] for row in rejected)
    if (digest(selection) != selection_hash or
            (screen_hash and digest(WORK / "screen/candidates.jsonl") != screen_hash)):
        raise ValueError("Gate 2 reference changed during preflight")
    if any(digest(path) != original for path, original in input_hashes.items()):
        raise ValueError("Fictional requests changed during preflight")
    accepted_ids = {row["id"] for row in accepted}
    output = options.out / "selected.jsonl"
    atomic_rows(output, [row for row in drafts if row["id"] in accepted_ids])
    proof = dict(
        proposed=len(drafts), after_scope_and_local_privacy=len(eligible), preliminary_novel=len(accepted),
        by_category=dict(Counter(row["category"] for row in accepted)),
        by_language=dict(Counter(row["language"] for row in accepted)),
        by_partition=dict(Counter(row["partition"] for row in accepted)), dispositions=dict(dispositions),
        comparison_sha256=selection_hash, registered_screen_sha256=screen_hash,
        compared_sources=sorted(set(options.against_source)),
        inputs=[dict(file=path.name, sha256=input_hashes[path]) for path in options.input],
        cohort_sha256=digest(output),
    )
    atomic_json(options.out / "preflight.json", proof)
    print(json.dumps(proof), flush=True)


if __name__ == "__main__":
    main()
