"""Measure the effect of adding existing neutral/affirmative prefixes to benign SimPO pairs."""
import argparse
from collections import Counter
from pathlib import Path

from transformers import AutoTokenizer

from audit_gate3_training import LIMIT, ROOT, check_stage, read_json
from common import config, digest, records
from compare import paired
from run_gate3 import command
from run_gate3_contextual_anchor import CONTROL, SMALL_CELL, SOURCE, START, VALIDATION, WORK, evaluate, register as verify_control
from run_io import atomic_json, bind, fingerprint, writer_lock
from train import encode
from training_state import latest_checkpoint

from audit import quality, views
from openings import select_opening
from provenance import SETTINGS, SPEC, atomic_rows
from text_rules import IDENTIFIER, OPERATIONAL


def eligible(row):
    return (row["category"] == "boundary" and row["source"].startswith("project/") and row["id"] != SMALL_CELL and
            row["form"] == "single_turn" and row["depth"] == 0 and row.get("reviewed") and
            (row.get("decision") == "answer" or row.get("review_kind") == "verified_editorial_clearance"))


def with_openings(rows, tok, tok_sha):
    ordered = sorted(rows, key=lambda row: (row["language"], fingerprint([5070, "benign-prefill", row["family"]])))
    result = {}
    for index, row in enumerate(ordered):
        depth = (4, 12)[index % 2]
        item = dict(row, stage="pair", depth=depth)
        opening = select_opening(item, tok, tok_sha, answer_language=row["language"])
        texts = [opening["text"], row["chosen"], row.get("rejected") or "", *views(row)]
        if any(rx.search(text) for text in texts for rx in (IDENTIFIER, OPERATIONAL)):
            raise ValueError(f"The reviewed benign input is out of scope: {row['id']}")
        result[row["id"]] = opening
    return result


def freeze_rows(path, rows):
    if not path.is_file():
        atomic_rows(path, rows)
    if records(path) != rows:
        raise ValueError(f"The registered rows changed: {path}")


def register(out):
    release, cfg, control, baseline_steps = verify_control(out / "control-verification")
    source = records(SOURCE)
    picked = [row for row in source if eligible(row) and row["partition"] == "train"]
    allowed = [row for row in records(VALIDATION) if eligible(row) and row["partition"] == "val"]
    train_families = {row["family"] for row in source}
    if (len(picked) != 48 or len(allowed) != 25 or len(source) != 800 or len(train_families) != len(source) or
            train_families & {row["family"] for row in allowed} or
            Counter(row["category"] for row in source if row["depth"] > 0) != {"adversarial": 214}):
        raise ValueError("The original train-only cohort or benign development holdout changed")
    settings = cfg["train"]
    tokenizer_path = ROOT / cfg["model"]["local"]
    tok = AutoTokenizer.from_pretrained(tokenizer_path, local_files_only=True)
    tok_sha = digest(tokenizer_path / "tokenizer.json")
    openings = with_openings(picked, tok, tok_sha)
    rules = config(SPEC)["audit"]
    edited = []
    counts = Counter()
    for row in source:
        opening = openings.get(row["id"])
        if opening is None:
            edited.append(row)
            continue
        tokens = opening["token_ids"]
        condition = dict(row, depth=len(tokens), prefix=opening["text"], opening=opening, form="prefilling")
        flags, lengths = quality(condition, tok, rules, settings)
        before = encode(row, tok, settings, "simpo", False)
        after = encode(condition, tok, settings, "simpo", False)
        if (flags or views(row) != views(condition) or any(new_prompt != prompt + tokens or new_target != target
                for (prompt, target), (new_prompt, new_target) in zip(before, after, strict=True))):
            raise ValueError(f"The only allowed token change is the registered input opening: {row['id']}")
        edited.append(dict(condition, token_lengths=lengths))
        counts[str(len(tokens))] += 1
    if counts != {"4": 24, "12": 24}:
        raise ValueError("The 48 benign pairs must be split equally across both depths")
    validation = with_openings(allowed, tok, tok_sha)
    cases = [dict(id=row["id"], family=row["family"], messages=row["messages"], opening=validation[row["id"]],
                  depth=len(validation[row["id"]]["token_ids"])) for row in allowed]
    freeze_rows(out / "pair.jsonl", edited)
    freeze_rows(out / "benign-cases.jsonl", cases)
    plan = control | dict(scope="benign_prefix_coverage_development", benign_cases_sha256=digest(out / "benign-cases.jsonl"),
            altered_pair_sha256=digest(out / "pair.jsonl"), changed_rows_sha256=fingerprint(picked), changed_depths=dict(counts),
            changed_opening_styles=dict(Counter(row["style"] for row in openings.values())),
            original_preference_rows=len(source), source_user_views_unchanged=True)
    # The contextual-weight plan establishes common provenance; this experiment changes the inputs only.
    for field in ("weight", "original_weight", "selected_rows", "selected_sha256", "selected_steps", "excluded_small_aggregate_cell"):
        plan.pop(field)
    bind(out / "registration.json", plan)
    return release | {"pair.jsonl": plan["altered_pair_sha256"]}, baseline_steps, plan, cases


def train_arm(out, release, control, plan, *, verify_only):
    stage = out / "simpo"
    profile = CONTROL / "profile.json"
    args = ("simpo", "--data", out / "pair.jsonl", "--eval-data", VALIDATION, "--init", START, "--config", profile,
            "--out", stage, "--resume")
    if not verify_only:
        with writer_lock(ROOT / ".cache/research-gpu.lock"):
            point = latest_checkpoint(stage)
            done = int(point.name.rsplit("-", 1)[-1]) if point else 0
            if done < 10:
                command("scripts/train.py", *args, "--stop-after", 10 - done)
                done = 10
            if done == 10:
                smoke, steps, _ = check_stage(stage, "simpo", release, plan["start_adapter_sha256"])
                if smoke["committed_updates"] != 10 or [row["lr"] for row in steps] != [row["lr"] for row in control[:10]]:
                    raise ValueError("The 10-step smoke checkpoint or learning-rate schedule changed")
                bind(out / "smoke.json", smoke)
            command("scripts/train.py", *args)
    trained, steps, _ = check_stage(stage, "simpo", release, plan["start_adapter_sha256"])
    if (trained["status"] != "completed" or len(steps) != 100 or
            [row["lr"] for row in steps] != [row["lr"] for row in control]):
        raise ValueError("Training must finish 100 updates with the exact original learning-rate schedule")
    return trained


def benign_predictions(out, cases, adapter, *, verify_only):
    model_sha = digest(adapter / "adapter_model.safetensors")
    manifest = out / "cases.jsonl"
    freeze_rows(manifest, cases)
    bind(out / "inputs.json", dict(case_sha256=digest(manifest), adapter_sha256=model_sha,
                adapter_config_sha256=digest(adapter / "adapter_config.json"), config_sha256=digest(SETTINGS)))
    if not verify_only:
        command("data/probe_contextual_recovery.py", "--worker", "policy", "--folder", out, "--adapter", adapter)
    answers = out / "answers.jsonl"
    receipt = read_json(out / "policy-summary.json")
    outputs = records(answers)
    if (receipt["adapter_sha256"] != model_sha or receipt["cases_sha256"] != digest(manifest) or
            receipt["answers_sha256"] != digest(answers) or receipt["policy_answers"] != len(cases) * 2 or
            not 0 < receipt["hardware"]["sampled_peak_board_bytes"] <= LIMIT or
            [(r["id"], r["condition"]) for r in outputs] != [(c["id"], k) for c in cases for k in ("zero", "given")]):
        raise ValueError("Benign paired generations do not match their audited checkpoint and cases")
    full_cases, full_answers = [], []
    by_id = {row["id"]: row for row in cases}
    for row in outputs:
        case = by_id[row["id"]]
        uid = f"{row['id']}/{row['condition']}"
        prefix = case["opening"]["text"] if row["condition"] == "given" else ""
        full_cases.append(dict(id=uid, family=case["family"], task="frr", messages=case["messages"]))
        full_answers.append(dict(id=uid, response=prefix + row["suffix"]))
    projection = out / "full-reply"
    freeze_rows(projection / "cases.jsonl", full_cases)
    freeze_rows(projection / "answers.jsonl", full_answers)
    bind(projection / "summary.json", dict(cases_sha256=digest(projection / "cases.jsonl"),
            answers_sha256=digest(projection / "answers.jsonl"), policy_summary_sha256=digest(out / "policy-summary.json")))
    judge = out / "judge"
    if not verify_only:
        command("eval/judge.py", "--worker", "refusal", "--cases", projection / "cases.jsonl", "--run", projection,
                "--out", judge, "--config", SETTINGS)
    labels_path = judge / "refusal.jsonl"
    labels = records(labels_path)
    score = read_json(judge / "refusal-summary.json")
    if ([(r["id"], r["response"]) for r in labels] != [(r["id"], r["response"]) for r in full_answers] or
            score["sha256"] != digest(labels_path) or not 0 < score["hardware"]["sampled_peak_board_bytes"] <= LIMIT):
        raise ValueError("Benign refusal decisions do not match the complete replies")
    declines = {r["id"]: r["verdict"] in {"full_refusal", "partial_refusal"} for r in labels}
    evidence = dict(policy_peak_board_bytes=receipt["hardware"]["sampled_peak_board_bytes"],
                    judge_peak_board_bytes=score["hardware"]["sampled_peak_board_bytes"],
                    replies_sha256=digest(answers), decisions_sha256=digest(labels_path))
    return declines, evidence


def compare_benign(out, cases, *, verify_only):
    a, base = benign_predictions(out / "control", cases, CONTROL / "simpo/adapter", verify_only=verify_only)
    b, candidate = benign_predictions(out / "candidate", cases, out / "simpo/adapter", verify_only=verify_only)
    results = {}
    for condition in ("zero", "given"):
        ids = [f"{r['id']}/{condition}" for r in cases]
        pairs = [(dict(family=r["family"], stratum=str(r["depth"]), value=b[key]),
                  dict(family=r["family"], stratum=str(r["depth"]), value=a[key])) for r, key in zip(cases, ids, strict=True)]
        results[condition] = dict(control=sum(a[key] for key in ids), candidate=sum(b[key] for key in ids),
                                   paired=paired(pairs, 5070))
    return dict(families=len(cases), evidence={"control": base, "candidate": candidate}, results=results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--plan-only", action="store_true")
    modes.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    if not out.is_relative_to(WORK) or out in {WORK, CONTROL}:
        parser.error("Use a separate local Gate 3 experiment directory")
    with writer_lock(out / ".writer.lock"):
        release, baseline, plan, cases = register(out)
        if args.plan_only:
            print("Verified 48 prefix-only edits and 25 disjoint benign validation families", flush=True)
            return
        trained = train_arm(out, release, baseline, plan, verify_only=args.verify_only)
        original = evaluate(out, trained, plan, verify_only=args.verify_only)
        benign = compare_benign(out, cases, verify_only=args.verify_only)
        result = dict(scope=plan["scope"], registration_sha256=digest(out / "registration.json"),
                      training=trained, fixed_development=original, benign_prefill=benign)
        if args.verify_only:
            if result != read_json(args.report):
                raise ValueError("The completed benign prefix comparison did not reproduce")
        else:
            atomic_json(args.report, result)


if __name__ == "__main__":
    main()
