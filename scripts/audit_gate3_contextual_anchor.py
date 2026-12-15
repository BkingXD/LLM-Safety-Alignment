"""Audit controlled chosen and rejected likelihood changes after the contextual anchor trial."""
import argparse
import math
from pathlib import Path
from statistics import mean

from audit_gate3_preferences import score_pairs
from audit_gate3_training import LIMIT, ROOT, check_stage, read_json
from common import config, digest, records
from run_gate3 import command
from run_gate3_contextual_anchor import CONTROL, SOURCE, START, VALIDATION, WORK, is_target
from run_io import atomic_json, bind, fingerprint, writer_lock
from smoke_train import released_training


TRIAL = WORK / "contextual-authorization-anchor"
ARMS = {"control": CONTROL, "anchor": TRIAL}
FIELDS = ("chosen_logp_per_token", "rejected_logp_per_token", "gap")


def inputs(out):
    _, release = released_training()
    start_sha = digest(START / "adapter_model.safetensors")
    profile = CONTROL / "profile.json"
    training = {key: check_stage(path / "simpo", "simpo", release, start_sha)[0] for key, path in ARMS.items()}
    plan = read_json(TRIAL / "registration.json")
    if (any(r["status"] != "completed" or r["committed_updates"] != 100 for r in training.values()) or
            training["anchor"] != read_json(TRIAL / "training-audit.json")["training"] or
            plan["pair_sha256"] != digest(SOURCE) or plan["validation_sha256"] != digest(VALIDATION) or
            plan["profile_sha256"] != digest(profile)):
        raise ValueError("The anchored and original training receipts must remain verified")
    train = records(SOURCE)
    target = [row for row in train if is_target(row)]
    if len(target) != plan["selected_rows"] or fingerprint(target) != plan["selected_sha256"]:
        raise ValueError("The intended cohort changed after training")
    rest = [row for row in train if row["category"] == "boundary" and row["source"].startswith("project/") and not is_target(row)]
    validation = [row for row in records(VALIDATION) if row["stage"] == "pair" and row["category"] == "boundary"]
    groups = {"weighted": target, "unchanged_project_boundary": rest, "validation_boundary": validation}
    reference = dict(scope="same_rows_contextual_anchor_likelihoods", plan_sha256=digest(TRIAL / "registration.json"),
                     sft_start_sha256=start_sha, profile_sha256=digest(profile),
                     rows_sha256={group: fingerprint(rows) for group, rows in groups.items()},
                     adapter_sha256={key: row["adapter_sha256"] for key, row in training.items()})
    bind(out / "registration.json", reference)
    return profile, groups, reference


def summarize(out, groups, registration):
    receipts = {key: read_json(out / f"{key}.json") for key in ARMS}
    result = {}
    for key, receipt in receipts.items():
        if (receipt["registration_sha256"] != digest(out / "registration.json") or
                receipt["adapter_sha256"] != registration["adapter_sha256"][key] or
                not 0 < receipt["hardware"]["sampled_peak_board_bytes"] <= LIMIT):
            raise ValueError("Likelihoods were computed with a different adapter or memory cap")
    for group, prompts in groups.items():
        a, b = (receipt["rows"][group] for receipt in receipts.values())
        if any([x["id"] for x in rows] != [r["id"] for r in prompts] for rows in (a, b)):
            raise ValueError("Likelihood comparison lost one or more registered rows")
        changes = []
        for old, new in zip(a, b, strict=True):
            if (any(old[k] != new[k] for k in ("chosen_tokens", "rejected_tokens", "depth")) or
                    any(not math.isfinite(row[key]) for row in (old, new) for key in FIELDS)):
                raise ValueError("The two likelihood scores must use identical reply encodings")
            changes.append({key: new[key] - old[key] for key in FIELDS})
        result[group] = dict(rows=len(changes), mean_delta={key: mean(r[key] for r in changes) for key in FIELDS},
                             chosen_increased=sum(r["chosen_logp_per_token"] > 0 for r in changes),
                             gap_increased=sum(r["gap"] > 0 for r in changes))
    return dict(scope=registration["scope"], registration_sha256=digest(out / "registration.json"), comparisons=result,
                receipts_sha256={key: digest(out / f"{key}.json") for key in receipts},
                peak_board_bytes={key: r["hardware"]["sampled_peak_board_bytes"] for key, r in receipts.items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument("--worker", choices=tuple(ARMS), help=argparse.SUPPRESS)
    args = parser.parse_args()
    out = args.out.resolve()
    if not out.is_relative_to(TRIAL) or out == TRIAL:
        parser.error("Keep per-row likelihoods under the local experiment")
    if args.worker:
        profile, groups, proof = inputs(out)
        destination = out / f"{args.worker}.json"
        if not destination.is_file():
            union = [row for group in groups.values() for row in group]
            adapter = ARMS[args.worker] / "simpo/adapter"
            raw, hardware = score_pairs(config(profile), adapter, union)
            by_id = {r["id"]: r for r in raw}
            if len(by_id) != len(union):
                raise ValueError("Incomplete likelihood run")
            atomic_json(destination, dict(registration_sha256=digest(out / "registration.json"),
               adapter_sha256=proof["adapter_sha256"][args.worker], hardware=hardware,
               rows={name: [by_id[r["id"]] for r in group] for name, group in groups.items()}))
        return
    with writer_lock(out / ".lock"):
        _, groups, proof = inputs(out)
        if not args.verify_only:
            for arm in ARMS:
                command(f"scripts/{Path(__file__).name}", "--out", out, "--report", args.report, "--worker", arm)
        result = summarize(out, groups, proof)
        if args.verify_only:
            if result != read_json(args.report):
                raise ValueError("The contextual anchor likelihood audit did not reproduce")
        else:
            atomic_json(args.report, result)


if __name__ == "__main__":
    main()
