"""Run Gate 2 with two Python hash seeds and verify the same audited outcome."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from run_io import atomic_json, writer_lock
from common import digest


ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "data/gate2"
REPORTS = ROOT / "reports"
SEEDS = (371, 812)
PIPELINE_FILES = (
    "raw/manifest.json", "screen/candidates.jsonl", "screen/quarantine.jsonl", "screen/manifest.json",
    "mining/observations.jsonl", "mining/teacher-packets.jsonl", "teacher/results.jsonl",
    "teacher/pair-length-observations.jsonl", "shape-repair/results.jsonl", "wildguard-native-review/results.jsonl",
    "selection/candidate-selection.jsonl", "selection/human-review20.jsonl",
)
REPORT_FILES = (
    "data_audit.md", "data_candidate_audit.json", "data_exclusion_sources.json", "data_independent_manifest.json",
    "data_length_repair.json", "data_mining.json", "data_pair_length_audit.json", "data_public_references.json",
    "data_similarity_check.json", "gate2_evidence.json", "gate2_status.json", "native_source_review.json",
    "teacher_service_status.json",
)
RECEIPT_DIRS = (
    "teacher/responses", "teacher/reviews", "shape-repair/edits", "shape-repair/fidelity", "shape-repair/reviews",
    "wildguard-native-review/receipts",
)


def relative(path):
    return str(path.relative_to(ROOT))


def snapshot():
    manifest = json.loads((WORK / "raw/manifest.json").read_text())
    ready = [tag for tag, meta in manifest["sources"].items() if meta["status"] == "ready"]
    source_reports = [REPORTS / f"data_{tag.removesuffix('_permission')}_source.json" for tag in ready]
    expected = [WORK / f"raw/{tag}.jsonl" for tag in ready]
    expected.extend(REPORTS / n for n in REPORT_FILES if n not in {"data_public_references.json", "data_pair_length_audit.json"})
    expected.extend(WORK / n for n in PIPELINE_FILES if n.split("/")[0] in {"raw", "screen", "mining", "selection"})
    optional = [WORK / n for n in PIPELINE_FILES] + [REPORTS / n for n in REPORT_FILES] + source_reports
    paths = set(expected + [p for p in optional if p.is_file()])
    proof = json.loads((REPORTS / "gate2_evidence.json").read_text())
    state = json.loads((REPORTS / "gate2_status.json").read_text())
    if (not proof["verified"] or proof["gate2_sha256"] != digest(REPORTS / "gate2_status.json") or
        proof["trainer_encodings_verified"] != state["provisional_selected"]):
        raise ValueError("Gate 2 evidence does not match its selected training encodings")
    if state["status"] == "passed":
        paths.update(ROOT / "data/frozen" / n for n in ("train.jsonl", "val.jsonl", "sft.jsonl", "pair.jsonl"))
    return {relative(p): digest(p) for p in sorted(paths)}


def receipts():
    return {relative(p): (digest(p), p.stat().st_mtime_ns) for directory in RECEIPT_DIRS
            for p in sorted((WORK / directory).rglob("*.json"))}


def replay(seed):
    log = ROOT / ".cache" / f"gate2-replay-{seed}.log"
    with log.open("w") as f:
        run = subprocess.run([sys.executable, "scripts/run_gate2.py"], cwd=ROOT, stdout=f, stderr=subprocess.STDOUT,
                             env=dict(os.environ, PYTHONHASHSEED=str(seed)), check=False)
    print(f"Gate 2 seed {seed} returned {run.returncode}. See {relative(log)}", flush=True)
    if run.returncode not in (0, 75):
        raise SystemExit(run.returncode)
    return run.returncode, snapshot(), receipts()


def main():
    with writer_lock(ROOT / ".cache/gate2-replay.lock"):
        initial = receipts()
        first_code, before, first_receipts = replay(SEEDS[0])
        final_code, after, last_receipts = replay(SEEDS[1])
        changes = sorted(p for p in before.keys() | after.keys() if before.get(p) != after.get(p))
        content = {p: checksum for p, (checksum, _) in last_receipts.items()}
        proof = dict(identical=not changes and first_code == final_code, exit_code=final_code,
                     interpreter_hash_seeds=list(SEEDS), differences=changes, files=after,
                     external_receipts_unchanged=first_receipts == last_receipts, external_receipt_count=len(last_receipts),
                     external_receipts_created_first_run=len(first_receipts.keys() - initial.keys()),
                     external_receipts_created_replay=len(last_receipts.keys() - first_receipts.keys()),
                     external_receipt_content_sha256=hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest())
        atomic_json(REPORTS / "gate2-resume-check.json", proof)
        print(json.dumps({k:v for k,v in proof.items() if k != "files"}), flush=True)
        return 0 if proof["identical"] and proof["external_receipts_unchanged"] else 1


if __name__ == "__main__":
    sys.exit(main())
