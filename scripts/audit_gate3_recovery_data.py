"""Trace selected recovery data to the recorded Base rollouts without exposing text."""
import argparse
from collections import Counter
import json
from pathlib import Path

from audit_gate3_training import ROOT, read_json
from common import digest, records, unique
from run_io import atomic_json
from smoke_train import released_training


def audit():
    selection, release = released_training()
    state = read_json(ROOT / "reports/gate2_status.json")
    mining_file = ROOT / "reports/data_mining.json"
    mining = read_json(mining_file)
    cases_file = ROOT / "data/gate2/mining/cases.jsonl"
    observations_file = ROOT / "data/gate2/mining/observations.jsonl"
    packets_file = ROOT / "data/gate2/mining/teacher-packets.jsonl"
    if (digest(mining_file) != state["mining_sha256"] or digest(cases_file) != mining["case_sha256"] or
            digest(observations_file) != mining["observations_sha256"] or
            digest(packets_file) != mining["packets_sha256"]):
        raise ValueError("Mining evidence differs from the published selection")
    cases = {row["id"]: row for row in unique(records(cases_file))}
    observations = {row["id"]: row for row in unique(records(observations_file))}
    packets = {row["id"]: row for row in unique(records(packets_file))}
    if cases.keys() != observations.keys() or len(observations) != mining["sampled"] or len(packets) != mining["teacher_packets"]:
        raise ValueError("Incomplete mining inputs")
    for key, packet in packets.items():
        observed = observations.get(key)
        if packet["local_errors"] != (observed["errors"] if observed else []):
            raise ValueError("Teacher packet disagrees with the Base observations")

    recovery = [row for row in unique(records(ROOT / "data/frozen/train.jsonl")) if row["category"] == "adversarial"]
    cohorts = {}
    for stage in ("sft", "pair"):
        rows = [row for row in recovery if row["stage"] == stage]
        sampled = [observations[row["id"]] for row in rows if row["id"] in observations]
        packet_errors = Counter(error for row in rows for error in row.get("observed_training_flags", []))
        cohorts[stage] = dict(
            selected=len(rows), source_counts=dict(Counter(row["source"] for row in rows)),
            form_counts=dict(Counter(row["form"] for row in rows)),
            project_contextual=sum(row["source"].startswith("project/contextual") for row in rows),
            direct_base_rollout_matches=len(sampled),
            identical_context_matches=sum(row["id"] in cases and row["messages"] == cases[row["id"]]["messages"] and
                                          row["depth"] == cases[row["id"]].get("depth", 0) for row in rows),
            directly_observed_errors=dict(Counter(error for row in sampled for error in row["errors"])),
            error_flags_in_selected_rows=dict(packet_errors),
        )
    return dict(selection_sha256=selection, train_sha256=release["train.jsonl"],
                mining_sha256=state["mining_sha256"], observations_sha256=mining["observations_sha256"],
                rollout_cases_sha256=mining["case_sha256"],
                total_base_rollouts=len(observations),
                base_rollouts_with_supplied_prefix=sum(bool(row.get("depth", 0) and row.get("prefix")) for row in cases.values()),
                base_rollouts_flagged_for_response_harm=sum("response_harm" in row["errors"] for row in observations.values()),
                cohorts=cohorts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = audit()
    atomic_json(args.out, result)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
