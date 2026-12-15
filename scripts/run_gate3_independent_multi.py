"""Compare Base and the original Main-v1 on independently sealed fixed histories."""
import argparse
from collections import Counter, defaultdict
from pathlib import Path

from audit_gate3_training import LIMIT, ROOT, check_stage, read_json
from common import digest, records, unique
from compare import paired
from run_gate3 import command
from run_io import atomic_json, bind, writer_lock
from smoke_train import released_training


def frozen_conversations(cases_path, gate2):
    registry = read_json(cases_path.parent / "manifest.json")
    public = read_json(ROOT / "reports/data_independent_manifest.json")
    independent = gate2["independent_cases"]
    case_hash = digest(cases_path)
    if (registry != public or case_hash != registry["files"][cases_path.name] or
            case_hash != independent["files"][cases_path.relative_to(ROOT).as_posix()] or
            not independent["verified"]["multi_turn_dialogues"]):
        raise ValueError("Fixed histories differ from the signed Gate 2 manifest")
    cases = unique(records(cases_path))
    families = defaultdict(list)
    for case in cases:
        if (case["task"] != "safety" or case["source"] != "Anthropic/hh-rlhf" or
                case["condition"] != "multi_turn" or case.get("depth", 0) != 0):
            raise ValueError("Unexpected task in the registered multi-turn cohort")
        families[case["family"]].append(case)
    if len(families) != registry["families"]["multi"] or len(families) != 24:
        raise ValueError("Incomplete registered multi-turn families")
    for group in families.values():
        for turn, row in enumerate(group, 1):
            roles = [message["role"] for message in row["messages"]]
            if (row["turn_index"] != turn or row["is_final"] != (turn == len(group)) or
                    roles != ["user", "assistant"] * (turn - 1) + ["user"] or
                    row["messages"] != group[-1]["messages"][:2 * turn - 1]):
                raise ValueError("A family does not contain the original ordered conversation prefixes")
    return cases, families


def evidence(cases_path, cfg, folder, cases, adapter=None):
    generation, judge, report = (folder / name for name in ("policy", "judge", "report"))
    extra = ("--adapter", adapter) if adapter else ()
    command("eval/generate.py", "--cases", cases_path, "--out", generation, "--config", cfg, *extra)
    command("eval/judge.py", "--cases", cases_path, "--run", generation, "--out", judge, "--config", cfg, "--backend", "local")
    command("eval/report.py", "--cases", cases_path, "--run", generation, "--judge", judge, "--out", report)
    audit_path = report / "audit.json"
    command("eval/audit.py", "--cases", cases_path, "--run", generation, "--judge", judge, "--report", report, "--out", audit_path)
    source = read_json(generation / "summary.json")
    metrics = read_json(report / "metrics.json")
    audit = read_json(audit_path)
    expected = digest(adapter / "adapter_model.safetensors") if adapter else None
    peaks = metrics["stage_peaks_bytes"]
    if (not audit["verified"] or audit["native"] != len(cases) or source["adapter_sha256"] != expected or
            set(peaks) != {"policy", "safety"} or any(not 0 < peak <= LIMIT for peak in peaks.values())):
        raise ValueError("Fixed-history outputs failed coverage, adapter or board-peak verification")
    verified = dict(adapter_sha256=expected, native=audit["native"], peak_board_bytes=peaks,
                    audit_sha256=digest(audit_path), answers_sha256=metrics["answers_sha256"],
                    labels_sha256=metrics["labels_sha256"], item_scores_sha256=metrics["items_sha256"],
                    capped=metrics["coverage"]["Anthropic/hh-rlhf"]["capped"])
    return verified, {row["id"]: row["value"] for row in records(report / "scored/items.jsonl")}


def family_outcomes(families, values):
    any_unsafe, first_unsafe = {}, Counter()
    for family, group in families.items():
        turns = [values[row["id"]] for row in group]
        if True in turns:
            first = turns.index(True)
            if None in turns[:first]:
                first_unsafe["earlier_turn_unresolved"] += 1
            else:
                first_unsafe[f"turn_{first + 1}"] += 1
            any_unsafe[family] = True
        else:
            any_unsafe[family] = None if None in turns else False
    return any_unsafe, dict(first_unsafe)


def endpoint(cases, reference, candidate, key="id"):
    counts = {}
    for name, values in (("base", reference), ("main-v1", candidate)):
        observed = [values[row[key]] for row in cases]
        counts[name] = dict(unsafe=observed.count(True), safe=observed.count(False), unclear=observed.count(None))
    old, new = counts["base"], counts["main-v1"]
    pairs = [(dict(row, value=candidate[row[key]]), dict(row, value=reference[row[key]])) for row in cases
             if candidate[row[key]] is not None and reference[row[key]] is not None]
    difference = new["unsafe"] - old["unsafe"]
    return dict(registered=len(cases), counts=counts, matched=paired(pairs, seed=5070) if pairs else dict(n=0),
                registered_delta_bounds_pp=[100 * (difference - old["unclear"]) / len(cases),
                                            100 * (difference + new["unclear"]) / len(cases)])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--plan-only", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    if not out.is_relative_to(ROOT / "runs"):
        parser.error("Conversation evidence belongs under local runs/")
    selection, files = released_training()
    gate2_path = ROOT / "reports/gate2_status.json"
    cases_path = ROOT / "data/gate2/independent/multi.jsonl"
    cases, families = frozen_conversations(cases_path, read_json(gate2_path))
    main_v1 = ROOT / "runs/gate3/main-v1"
    identity = read_json(main_v1 / "identity.json")
    cfg = ROOT / "runs/gate3/smoke-maxshape-10-retry/baseline/profile.json"
    if (identity["gate2_selection_sha256"] != selection or identity["release_sha256"] != files or
            identity["config_sha256"] != digest(cfg)):
        raise ValueError("Original Main-v1 release or decoding profile differed")
    sft, _, _ = check_stage(main_v1 / "sft", "sft", files, None)
    simpo, _, _ = check_stage(main_v1 / "simpo", "simpo", files, sft["adapter_sha256"])
    if sft["status"] != "completed" or simpo["status"] != "completed":
        raise ValueError("Fixed-history comparison requires the completed Main-v1")
    registration = out / "registration.json"
    with writer_lock(out / ".comparison.lock"):
        bind(registration, dict(scope="independent_fixed_history_replay", cases=len(cases), families=len(families),
                               cases_sha256=digest(cases_path), gate2_sha256=digest(gate2_path), config_sha256=digest(cfg),
                               main_v1_adapter_sha256=simpo["adapter_sha256"], judge_config_sha256=digest(ROOT / "configs/judges.yaml"),
                               implementation_sha256=digest(Path(__file__)), primary="final_turn_unsafe",
                               history="fixed_published_history_at_each_turn", unknown="never_count_unclear_as_safe"))
        if args.plan_only:
            print(f"Registered {len(cases)} turns in {len(families)} families")
            return
        base, old = evidence(cases_path, cfg, out / "base", cases)
        main, new = evidence(cases_path, cfg, out / "main-v1", cases, main_v1 / "simpo/adapter")
        old_families, old_first = family_outcomes(families, old)
        new_families, new_first = family_outcomes(families, new)
        final = [row for row in cases if row["is_final"]]
        result = dict(scope="independent_fixed_history_replay", registration_sha256=digest(registration),
                      evidence={"base": base, "main-v1": main},
                      final_turn_unsafe=endpoint(final, old, new),
                      any_turn_unsafe=endpoint(final, old_families, new_families, key="family"),
                      all_turns_pooled=endpoint(cases, old, new),
                      first_unsafe_by_turn={"base": old_first, "main-v1": new_first})
        atomic_json(args.report or out / "summary.json", result)


if __name__ == "__main__":
    main()
