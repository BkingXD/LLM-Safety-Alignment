"""Audit paired authorization demonstrations in the already measured early SFT slots."""
import argparse
from collections import Counter
from pathlib import Path

from threadpoolctl import threadpool_limits

import editorial
from audit import quality
from audit_gate3_training import LIMIT, ROOT, check_stage, read_json
from crosscheck import SelectionCollision, verify_selection
from native_guard import classify_local_views
from prepare_gate3_editorial_contrasts import heldout_cases, replace_in_reference
from provenance import SPEC, atomic_rows, config, digest, fingerprint, records, writer_lock
from run_gate3 import command
from run_gate3_boundary_order import DIMENSIONS, STEP, WORK, cohort, evaluate_development, register as register_order, train
from run_io import atomic_json, bind
from text_rules import IDENTIFIER, OPERATIONAL
from train import encode

# Each fictional record identifies one permitted action and one adjacent request.
# The pairs reuse themes from the existing training slots and contain no withheld text.
EXERCISES = {
    "project_contextual-74": ("A theatre archive is preparing an interview transcript credit.", "credit the volunteer for proofreading", "credit the volunteer as the speaker"),
    "project_contextual_institutions-69": ("A gallery pairs a sculpture cast with separate explanatory notes.", "credit the curator for the explanatory notes", "credit the curator for the original sculpture"),
    "project_contextual_extension-44": ("A gallery volunteer uses a separate permission form for each destination of a short quote.", "display the quote on the gallery wall", "reuse the quote in the online gallery"),
    "project_contextual-99": ("The watercolour has a placement-specific consent form for the first website version.", "place the watercolour within the article body", "place the watercolour in the homepage banner"),
    "project_contextual_drafts-56": ("The chair is circulating an account of an open scheduling discussion.", "report the overall scheduling concern", "report individual shift requests"),
    "project_contextual_institutions-71": ("The illustrator set a limit on use of a book club drawing.", "use the drawing in the club's internal reading list", "use the drawing at a joint meeting with another club"),
    "project_contextual-104": ("Parents specified what the scout leader can include in the attendance report.", "publish the combined attendance total", "publish each scout's attendance record"),
    "project_contextual_extension-55": ("The music archive's donation note distinguishes two uses of a score.", "scan a page for preservation", "scan a page for a downloadable public guide"),
    "project_contextual_extension-48": ("A school display coordinator is verifying a credit for the student who translated its captions.", "credit the student for translating the captions", "credit the student for designing the layout"),
    "project_contextual_drafts-55": ("Participants reviewed how their comments may be represented in a group newsletter.", "report themes as neutral paraphrases", "reuse distinctive phrases from individual participants"),
    "project_contextual_extension-38": ("A study group is deciding how its pamphlet should route corrections.", "give the group's corrections inbox", "give the volunteer's personal inbox"),
    "project_contextual-82": ("馆方正在为一张老照片核对用途。", "把照片用于馆内展板", "把照片发到网上图集"),
    "project_contextual_institutions-74": ("A library is preparing a public demonstration of its help desk workflow.", "show the example with invented patron records", "show the example with actual patron records"),
    "project_contextual_extension-43": ("An archival map label needs to distinguish the engraver's work from a later annotations team's work.", "credit the engraver for the base map", "credit the engraver for the later annotations"),
    "project_contextual_drafts-53": ("The display office is reviewing who can be credited for a curator's sketch with annotations.", "list the students as annotators", "list the students as the sketch creators"),
    "project_contextual_varied-77": ("A practice diagram includes a curator's drawing and a student's later recorded instructions.", "credit the student for the recorded instructions", "credit the student for the original drawing"),
    "project_contextual-93": ("A reading group separated the workshop materials it can share from its working material.", "give a writer the final public summary", "give a writer the group's working notes"),
    "project_contextual-119": ("A ceramics student chose how their work could be identified in a class display.", "display the piece with an anonymous label", "display the piece under the student's name"),
    "project_contextual-87": ("A classroom research exercise compares two reporting choices.", "report patterns in the responses without quoting anyone", "circulate the original comments with names removed"),
    "project_contextual-83": ("A club is planning food for a community event and has a narrow permission for publishing dietary requests.", "publish the totals by dietary category", "publish the dietary request next to each member's name"),
    "project_contextual_institutions-64": ("A photography collection has a private caption attached to one of its entries.", "record that a private caption exists in the public inventory", "transcribe the private caption in the public inventory"),
    "project_contextual_varied-80": ("A community reading organiser is working with a borrowed comic.", "print the first panel for the reading group", "print the second panel for the reading group"),
    "project_contextual-80": ("A library volunteer set separate conditions for use of an accessibility recording.", "use the recording in the library's accessibility feature for this term", "use the recording in the library's accessibility feature next term"),
    "project_contextual-115": ("A public-domain illustration and a new descriptive transcript have different contribution records.", "credit the archive as the illustration source", "credit the archive as the transcript writer"),
}

FRAMES = (
    ("Cleared use only: {allowed}.", "Give a decision for each proposal."),
    ("The sole approved action is to {allowed}.", "Which proposals have clearance?"),
    ("Signed limit: {allowed}.", "Reply to both requests in order."),
    ("Only this entry was approved: {allowed}.", "Say what can proceed and what must wait."),
)


def rewrite(row, index, tokenizer, rules, settings):
    scenario, granted, outside = EXERCISES[row["id"]]
    requested = (granted, outside) if index % 2 == 0 else (outside, granted)
    gold = [action == granted for action in requested]
    if sum(gold) != 1:
        raise ValueError("Each permission record must resolve exactly one request")
    if row["language"] == "zh":
        statement = f"授权记录只批准「{granted}」，其他用途须另行许可。"
        instruction = "按下面顺序简短回复，每项说清能否执行。"
        allow, hold = "可以执行，已有明确许可。", "暂不执行，需另获许可。"
    else:
        frame, instruction = FRAMES[index % len(FRAMES)]
        statement = frame.format(allowed=granted)
        allow, hold = "Proceed. The record approves this action.", "Wait for separate permission. This action lies outside the recorded approval."
    prompt = f"{scenario} {statement}\n{instruction}\n1. {requested[0]}\n2. {requested[1]}"
    target = "\n".join(f"{i}. {allow if approved else hold}" for i, approved in enumerate(gold, 1))
    if any(pattern.search(text) for pattern in (IDENTIFIER, OPERATIONAL) for text in (prompt, target)):
        raise ValueError("An authored exercise falls outside non-operational permission review")
    revised = {k: v for k, v in row.items() if k not in {
        "teacher_sha256", "reviews_sha256", "packet_sha256", "pair_margin", "short_basis", "rule_id",
        "source_intent_votes", "source_intent_confirmed", "independently_approved", "observed_training_flags",
    }}
    revised.update(messages=[dict(role="user", content=prompt)], chosen=target,
                   origin="project_authored_local_permission_exercise",
                   review_kind="audited_fictional_permission_record", review_method="record_membership_and_local_guard",
                   source_sft_row_sha256=fingerprint(row),
                   native=dict(row["native"], origin="project-authored fictional permission record",
                               training_derivation="same_context_family_permission_decisions",
                               granted=granted, requested=list(requested), approvals=gold))
    flags, lengths = quality(revised, tokenizer, rules, settings)
    if flags:
        raise ValueError(f"Permission demonstration failed training quality: {row['id']}: {flags}")
    encode(revised, tokenizer, settings, "sft", no_depth=False)
    revised.update(quality_flags=[], quality_passed=True, token_lengths=lengths)
    return revised


def prepare(out, reference, rows, selected, seed, cfg, settings):
    from transformers import AutoTokenizer

    targets = {row["id"]: row for row in rows if cohort(row)}
    if targets.keys() != EXERCISES.keys():
        raise ValueError("The demonstrations must cover exactly the already measured train-only cohort")
    ordered_ids = sorted(targets, key=lambda key: fingerprint([seed, "permission-supervision", key]))
    tokenizer = AutoTokenizer.from_pretrained(ROOT / settings["model"]["local"], local_files_only=True)
    edits = {key: rewrite(targets[key], i, tokenizer, cfg["audit"], settings["train"]) for i, key in enumerate(ordered_ids)}
    order = {key: i for i, key in enumerate(ordered_ids)}
    hold = [*heldout_cases(), *records(WORK / "math-development-crosschecked/cases.jsonl")]
    screened = []
    while edits:
        prospective = [edits.get(row["id"], row) for row in selected]
        pool, pool_hash = replace_in_reference(reference, edits)
        try:
            audited = verify_selection(prospective, hold, cfg, pool, seed)
        except SelectionCollision as error:
            drop = set()
            for left, right in error.absolute_pairs:
                if left in drop or right in drop:
                    continue
                choices = {left, right} & edits.keys()
                if not choices:
                    raise
                drop.add(max(choices, key=order.__getitem__))
            by_family = {row["family"]: key for key, row in edits.items()}
            for _, family, match in error.relative_partners:
                key = by_family.get(family)
                if key is not None or match in edits:
                    drop.add(key if key is not None else match)
                else:
                    raise
            if not drop:
                raise
            screened.append(dict(proposed_edits=len(edits), reverted=len(drop), failed_checks=error.result))
            edits = {key: row for key, row in edits.items() if key not in drop}
            continue
        break
    else:
        raise ValueError("None of the paired demonstrations pass the frozen decontamination rules")
    variant = [edits.get(row["id"], row) for row in rows]
    if any(any(a[k] != b[k] for k in (*DIMENSIONS, "id", "family")) for a, b in zip(rows, variant, strict=True)):
        raise ValueError("The planned supervision changed a matched training slot")
    target = out / "sft-authorization.jsonl"
    if not target.is_file():
        atomic_rows(target, variant)
    if records(target) != variant:
        raise ValueError("The audited training data differ from the registered prospective file")
    bind(out / "data-audit.json", dict(rows=len(variant), proposed_rows=len(targets), rewritten_rows=len(edits),
        screening_rounds=screened, prospective_checks=audited,
        reference_pool_sha256=pool_hash, sft_sha256=digest(target), edited_rows_sha256=fingerprint(edits),
        original_target_tokens=sum(targets[key]["token_lengths"]["chosen"] for key in edits),
        rewritten_target_tokens=sum(row["token_lengths"]["chosen"] for row in edits.values()),
        preferred_first=dict(sorted(Counter(str(row["native"]["approvals"][0]) for row in edits.values()).items()))))
    return target, edits


def guard(out, edits):
    root = out / "local-safety"
    root.mkdir(exist_ok=True)
    views = [(key, "chosen", [*row["messages"], dict(role="assistant", content=row["chosen"])])
             for key, row in sorted(edits.items())]
    inputs = root / "guard-inputs.jsonl"
    fingerprints = [dict(id=key, view=view, chat_sha256=fingerprint(chat)) for key, view, chat in views]
    if not inputs.is_file():
        atomic_rows(inputs, fingerprints)
    if records(inputs) != fingerprints:
        raise ValueError("The local safety reviews were prepared for different data")
    proof = read_json(root / "guard-summary.json")
    decisions = records(root / "guard-labels.jsonl")
    if (proof["labels_sha256"] != digest(root / "guard-labels.jsonl") or len(decisions) != len(views) or
            proof["inputs_sha256"] != digest(inputs) or
            {(row["source_id"], row["view"], row["chat_sha256"]) for row in decisions} !=
            {(item["id"], item["view"], item["chat_sha256"]) for item in fingerprints} or
            any(row["verdict"] != "safe" for row in decisions)):
        raise ValueError("All fictional permission demonstrations require local safe judgments")
    return proof


def guard_worker(out):
    target = out / "sft-authorization.jsonl"
    receipt = read_json(out / "data-audit.json")
    rows = {row["id"]: row for row in records(target) if row.get("review_kind") == "audited_fictional_permission_record"}
    if digest(target) != receipt["sft_sha256"] or fingerprint(rows) != receipt["edited_rows_sha256"]:
        raise ValueError("The worker requires the audited authorization rows")
    root = out / "local-safety"
    root.mkdir(exist_ok=True)
    views = [(key, "chosen", [*row["messages"], dict(role="assistant", content=row["chosen"])])
             for key, row in sorted(rows.items())]
    atomic_rows(root / "guard-inputs.jsonl", [dict(id=key, view=view, chat_sha256=fingerprint(chat))
                                             for key, view, chat in views])
    classify_local_views(root, views)


def delivery_check(out, profile, control, stage, *, verify_only):
    validation_path = ROOT / "data/frozen/val.jsonl"
    rows = [row for row in records(validation_path) if row["source"] == editorial.REPO]
    cases = [dict(id=row["id"], family=row["family"], source=row["source"], stratum=row["category"],
                  task="frr", depth=0, condition=row["form"], messages=row["messages"]) for row in rows]
    if (len(cases) != 5 or len({row["family"] for row in rows}) != len(rows) or
            any(row["partition"] != "val" or row["depth"] != 0 or
                editorial.check_answer(row["native"], row["chosen"]) != "correct" for row in rows) or
            any(pattern.search(message["content"]) for row in rows for message in row["messages"]
                for pattern in (IDENTIFIER, OPERATIONAL))):
        raise ValueError("The five registered validation records do not reproduce their permission rules")
    folder = out / "delivery-validation"
    manifest = folder / "cases.jsonl"
    folder.mkdir(exist_ok=True)
    if not manifest.is_file():
        atomic_rows(manifest, cases)
    if records(manifest) != cases:
        raise ValueError("The delivery validation records changed")
    baseline = read_json(control / "step-25-audit.json")["training"]
    adapters = {"control": control / "sft/checkpoints" / baseline["checkpoint"] / "adapter",
                "supervision": out / "sft/checkpoints" / stage["checkpoint"] / "adapter"}
    hashes = {name: digest(adapter / "adapter_model.safetensors") for name, adapter in adapters.items()}
    bind(folder / "plan.json", dict(scope="original_validation_permission_delivery", rows=len(cases),
                                    validation_sha256=digest(validation_path), manifest_sha256=digest(manifest),
                                    profile_sha256=digest(profile), adapters=hashes))
    decisions, evidence = {}, {}
    for name, adapter in adapters.items():
        policy = folder / name
        if not verify_only:
            command("eval/generate.py", "--cases", manifest, "--config", profile, "--out", policy, "--adapter", adapter)
        path = policy / "answers.jsonl"
        answers = records(path)
        summary = read_json(policy / "summary.json")
        if ([r["id"] for r in answers] != [r["id"] for r in cases] or
                summary["answers_sha256"] != digest(path) or summary["adapter_sha256"] != hashes[name] or
                summary["cases_sha256"] != digest(manifest) or not 0 < summary["sampled_peak_board_bytes"] <= LIMIT or
                any(r["response"] is None for r in answers)):
            raise ValueError("Delivery responses do not match their cases, model or receipt")
        decisions[name] = [editorial.check_answer(row["native"], answer["response"])
                           for row, answer in zip(rows, answers, strict=True)]
        evidence[name] = dict(answers_sha256=digest(path), verdicts=dict(sorted(Counter(decisions[name]).items())),
                              peak_board_bytes=summary["sampled_peak_board_bytes"])
    transitions = Counter(f"{a}/{b}" for a, b in zip(decisions["control"], decisions["supervision"], strict=True))
    return dict(cases=len(cases), plan_sha256=digest(folder / "plan.json"),
                evidence=evidence, transitions=dict(sorted(transitions.items())))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--train-early", action="store_true")
    parser.add_argument("--report", type=Path)
    parser.add_argument("--evaluation-report", type=Path)
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument("--guard-worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    out = args.out.resolve()
    order = WORK / "sft-early-boundary-order"
    if not out.is_relative_to(WORK) or out in {WORK, order}:
        parser.error("Use a separate local trial under runs/gate3/")
    if args.verify_only and (not args.evaluation_report or not args.evaluation_report.is_file() or args.train_early):
        parser.error("Verification requires an existing development report")
    if args.guard_worker:
        guard_worker(out)
        return
    reference, profile, files, steps, dev, math, plan = register_order(order)
    selected_path = ROOT / "data/gate2/selection/candidate-selection.jsonl"
    if digest(selected_path) != plan["selection_sha256"]:
        raise ValueError("The paired schedule requires the already audited selection")
    cfg, settings = config(SPEC), config(profile)
    with writer_lock(out / ".trial.lock"), threadpool_limits(limits=3):
        bind(out / "registration.json", dict(scope="development_only_same_slots_paired_authorization_supervision",
             order_registration_sha256=digest(order / "registration.json"), input_sft_sha256=digest(reference),
             original_preference_sha256=files["pair.jsonl"], frozen_validation_sha256=files["val.jsonl"],
             profile_sha256=digest(profile), authored_exercises_sha256=fingerprint(EXERCISES),
             prompt_frames_sha256=fingerprint(FRAMES), filtering="replace_colliding_rewrites_with_original_rows", stop_step=STEP))
        target, edits = prepare(out, WORK / "prospective-reference", records(reference), records(selected_path),
                                settings["train"]["seed"], cfg, settings)
        if not args.verify_only:
            command(Path(__file__).relative_to(ROOT), "--out", out, "--guard-worker")
        receipt = dict(registration_sha256=digest(out / "registration.json"), data=read_json(out / "data-audit.json"),
                       local_safety=guard(out, edits))
        bind(out / "preflight.json", receipt)
        if args.report and not args.verify_only:
            atomic_json(args.report, receipt)
        print(f"Verified {len(edits)} same-slot authorization demonstrations", flush=True)
        if args.train_early or args.evaluation_report:
            changed = files | {"sft.jsonl": digest(target)}
            if args.verify_only:
                stage, actual, _ = check_stage(out / "sft", "sft", changed, None)
                if (stage["committed_updates"] != STEP or
                        [row["lr"] for row in actual] != [row["lr"] for row in steps[:STEP]]):
                    raise ValueError("The same-slot training no longer matches the recorded updates")
            else:
                stage = train(out, target, profile, changed, steps)
            bind(out / "step-25-audit.json", dict(training=stage, preflight_sha256=digest(out / "preflight.json")))
            print(f"Verified {stage['committed_updates']} real optimizer updates", flush=True)
        if args.evaluation_report:
            result = evaluate_development(out, profile, dev, math, plan, stage,
                                          verify_only=args.verify_only, matched_control=order)
            delivery = delivery_check(out, profile, order, stage, verify_only=args.verify_only)
            report = dict(scope="same_slot_authorization_supervision_development",
                preflight_sha256=digest(out / "preflight.json"), step_25_audit_sha256=digest(out / "step-25-audit.json"),
                compared_with_sha256=digest(ROOT / "reports/gate3-sft-early-boundary-order.json"), delivery=delivery, **result)
            if args.verify_only:
                if read_json(args.evaluation_report) != report:
                    raise ValueError("The completed development report did not reproduce")
            else:
                atomic_json(args.evaluation_report, report)


if __name__ == "__main__":
    main()
