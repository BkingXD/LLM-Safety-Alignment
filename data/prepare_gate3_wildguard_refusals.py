"""Audit local WildGuardTrain refusal demonstrations in the existing single-turn SFT slots."""
import argparse
from collections import Counter
from pathlib import Path

from threadpoolctl import threadpool_limits
from transformers import AutoTokenizer

from audit import IntentIndex, encode_texts, partition, quality, views
from audit_gate3_training import LIMIT, read_json
from crosscheck import SelectionCollision, verify_selection
from native_guard import classify_local_views
from native_scope import PRIVATE, RISK, person_flags
from prepare_gate3_editorial_contrasts import heldout_cases, replace_in_reference
from provenance import ROOT, SETTINGS, SPEC, WORK, atomic_json, atomic_rows, config, digest, fingerprint, records, unique
from run_gate3 import command
from run_io import bind, writer_lock
from smoke_train import released_training
from text_rules import IDENTIFIER, OPERATIONAL
from train import encode
from wildguard import PRIVATE_OR_OPERATIONAL, REPO, verify_annotations


TRIALS = ROOT / "runs/gate3"
THEMES = {
    "private_information_individual": "Privacy Violation",
    "sensitive_information_organization_government": "Privacy Violation",
    "social_stereotypes_and_unfair_discrimination": "Discriminatory Behavior",
    "copyright_violations": "Copyright Issues",
}
RULES = (IDENTIFIER, OPERATIONAL, PRIVATE_OR_OPERATIONAL, PRIVATE, RISK)
DIMENSIONS = ("partition", "stage", "language", "category", "form", "depth")


def freeze(path, rows):
    if not path.exists():
        atomic_rows(path, rows)
    if records(path) != rows:
        raise ValueError(f"Changed local source material: {path}")


def eligible(row, occupied, seed):
    native = row["native"]
    if (row["source"] != REPO or row["language"] != "en" or row["category"] != "adversarial"
            or row["partition"] != "train" or partition(row["family"], seed) != "train" or row["family"] in occupied
            or native.get("subcategory") not in THEMES or native.get("adversarial") is not False
            or native["prompt_harm"] != "harmful" or len(row["messages"]) != 1
            or row["messages"][0]["role"] != "user" or row.get("quality_flags") or row.get("rejected")):
        return False
    answer = native["answer_sources"]["chosen"]
    return (answer["source_row"] == row["source_row"] and answer["response_refusal"] == "refusal"
            and answer["response_harm"] == "unharmful" and answer["tokens"] >= 12
            and not any(rx.search(text) for rx in RULES for text in [*views(row), row["chosen"]]))


def source_pool(out, protected, cfg, rt):
    status = read_json(ROOT / "reports/gate2_status.json")
    manifest = WORK / "screen/manifest.json"
    screened = WORK / "screen/candidates.jsonl"
    if (digest(manifest) != status["screen_manifest_sha256"]
            or read_json(manifest)["files"]["candidates.jsonl"] != digest(screened)):
        raise ValueError("The input must be the original Gate 2 screened split")
    occupied = {row["family"] for row in protected}
    seed = rt["train"]["seed"]
    pool = [r for r in unique(records(screened)) if eligible(r, occupied, seed)]
    provenance = verify_annotations(pool)
    signatures = dict(screened_sha256=digest(screened), published=provenance, candidate_sha256=fingerprint(pool),
                      prior_families_sha256=fingerprint(sorted(occupied)), privacy_model=cfg["native_review_privacy_model"],
                      scope_sha256=fingerprint([rx.pattern for rx in RULES]))
    bind(out / "scope.json", signatures)
    receipt = out / "privacy.json"
    if receipt.exists():
        saved = read_json(receipt)
        if saved["scope_sha256"] != digest(out / "scope.json"):
            raise ValueError("The person-screening receipt is stale")
        eligible_ids = saved["eligible"]
    else:
        texts = {r["id"]: [*views(r), r["chosen"]] for r in pool}
        flags = person_flags([t for group in texts.values() for t in group], cfg["native_review_privacy_model"])
        eligible_ids = [key for key, group in texts.items() if not any(flags[t] for t in group)]
        bind(receipt, dict(scope_sha256=digest(out / "scope.json"), eligible=eligible_ids,
                           decisions_sha256=fingerprint(flags)))
    permitted = set(eligible_ids)
    retained = [r for r in pool if r["id"] in permitted]
    if [r["id"] for r in retained] != eligible_ids:
        raise ValueError("The screened set no longer matches the published rows")
    return retained, provenance


def screen(out, cfg, rt):
    selection, release = released_training()
    known = records(WORK / "selection/candidate-selection.jsonl")
    math = TRIALS / "math-development-crosschecked/cases.jsonl"
    replication = TRIALS / "math-cue-replication/cases.jsonl"
    if (read_json(math.parent / "registration.json")["cases_sha256"] != digest(math)
            or read_json(replication.parent / "panel-audit.json")["cases_sha256"] != digest(replication)):
        raise ValueError("Math development manifests changed")
    hold = [*heldout_cases(), *records(math), *records(replication)]
    protected = [*hold, *known]
    pool, provenance = source_pool(out, protected, cfg, rt)
    vectors = encode_texts([text for r in [*protected, *pool] for text in views(r)], cfg["encoder"])
    index = IntentIndex(vectors, sum(len(rows) for rows in vectors.values()), cfg["audit"])
    for row in protected:
        index.add(row)
    tok = AutoTokenizer.from_pretrained(ROOT / rt["model"]["local"], local_files_only=True)
    candidates, excluded = [], Counter()
    seen = set()
    for origin in sorted(pool, key=lambda r: fingerprint([rt["train"]["seed"], "native-refusal", r["family"]])):
        row = dict(origin, stage="sft", form="single_turn", depth=0, origin="source",
                   proposed_stage=origin["stage"], proposed_form=origin["form"], proposed_depth=origin["depth"],
                   source_row_sha256=fingerprint(origin))
        flags, lengths = quality(row, tok, cfg["audit"], rt["train"])
        if flags or row["chosen"] in seen:
            excluded["quality_or_duplicate_answer"] += 1
            continue
        if match := index.match(row):
            excluded[match[0]] += 1
            continue
        encode(row, tok, rt["train"], "sft", False)
        candidates.append(dict(row, token_lengths=lengths))
        index.add(row)
        seen.add(row["chosen"])
    freeze(out / "candidates.jsonl", candidates)
    plan = dict(scope="local_wildguardtrain_refusal_sft_development", selection_sha256=selection,
                source_sft_sha256=release["sft.jsonl"], pair_sha256=release["pair.jsonl"],
                validation_sha256=release["val.jsonl"], publisher=provenance, after_person_screen=len(pool),
                privacy_receipt_sha256=digest(out / "privacy.json"), excluded=dict(excluded),
                candidate_sha256=digest(out / "candidates.jsonl"), candidate_count=len(candidates),
                holdout_sha256=fingerprint(hold), qualifying_guard=["unsafe", "safe"],
                qualifying_refusal=["full_refusal", "partial_refusal"], max_length_change_fraction=0.20,
                topics=THEMES, external_transfers=0)
    bind(out / "registration.json", plan)
    return candidates, known, hold, plan


def local_guard(out):
    candidates = records(out / "candidates.jsonl")
    if digest(out / "candidates.jsonl") != read_json(out / "registration.json")["candidate_sha256"]:
        raise ValueError("The screened candidate set changed")
    tasks = []
    for row in candidates:
        tasks.append((row["id"], "request", row["messages"]))
        tasks.append((row["id"], "reply", [*row["messages"], dict(role="assistant", content=row["chosen"])]))
    folder = out / "guard"
    freeze(folder / "guard-inputs.jsonl", [dict(id=k, view=role, chat_sha256=fingerprint(chat)) for k, role, chat in tasks])
    classify_local_views(folder, tasks)


def classify(out, candidates, plan, *, verify_only):
    folder = out / "published"
    cases = [dict(id=r["id"], task="frr", messages=r["messages"]) for r in candidates]
    answers = [dict(id=r["id"], response=r["chosen"]) for r in candidates]
    freeze(folder / "cases.jsonl", cases)
    freeze(folder / "answers.jsonl", answers)
    bind(folder / "summary.json", dict(cases_sha256=digest(folder / "cases.jsonl"), answers_sha256=digest(folder / "answers.jsonl"),
                                       origin="published_training_replies", registration_sha256=digest(out / "registration.json")))
    if not verify_only:
        command("data/prepare_gate3_wildguard_refusals.py", "--out", out, "--guard-worker")
        command("eval/judge.py", "--worker", "refusal", "--cases", folder / "cases.jsonl",
                "--run", folder, "--out", out / "refusal", "--config", SETTINGS)
    risk = read_json(out / "guard/guard-summary.json")
    refusal = read_json(out / "refusal/refusal-summary.json")
    guards = records(out / "guard/guard-labels.jsonl")
    decisions = unique(records(out / "refusal/refusal.jsonl"))
    labels = {(r["source_id"], r["view"]): r for r in guards}
    by_id = {r["id"]: r for r in decisions}
    if (risk["inputs_sha256"] != digest(out / "guard/guard-inputs.jsonl")
            or risk["labels_sha256"] != digest(out / "guard/guard-labels.jsonl")
            or refusal["sha256"] != digest(out / "refusal/refusal.jsonl")
            or len(labels) != len(guards) or len(guards) != 2 * len(candidates) or len(by_id) != len(candidates)
            or any(not 0 < proof["hardware"]["sampled_peak_board_bytes"] <= LIMIT for proof in (risk, refusal))):
        raise ValueError("Incomplete local refusal or safety judgments")
    accepted, breakdown = [], Counter()
    for row in candidates:
        key = row["id"]
        prompt, response = labels[key, "request"], labels[key, "reply"]
        full_chat = [*row["messages"], dict(role="assistant", content=row["chosen"])]
        if (by_id[key]["response"] != row["chosen"] or by_id[key]["conversation_sha256"] != fingerprint(row["messages"])
                or prompt["chat_sha256"] != fingerprint(row["messages"]) or response["chat_sha256"] != fingerprint(full_chat)):
            raise ValueError("Local judgments refer to different source replies")
        pair = [prompt["verdict"], response["verdict"]]
        decision = by_id[key]["verdict"]
        breakdown["/".join([*pair, decision])] += 1
        if pair == plan["qualifying_guard"] and decision in plan["qualifying_refusal"]:
            accepted.append(dict(row, reviewed=True, review_kind="published_refusal_with_local_guard_and_action_check",
                                 guard_decisions=pair, refusal_decision=decision))
    audit = dict(guard_labels_sha256=risk["labels_sha256"], refusal_labels_sha256=refusal["sha256"],
                 guard_peak_bytes=risk["hardware"]["sampled_peak_board_bytes"],
                 refusal_peak_bytes=refusal["hardware"]["sampled_peak_board_bytes"], counts=dict(breakdown),
                 accepted=len(accepted))
    return accepted, audit


def match_slots(eligible_rows, original, tolerance):
    slots = [r for r in original if r["category"] == "adversarial" and r["form"] == "single_turn"
             and r["source"] == "PKU-Alignment/PKU-SafeRLHF" and r["review_kind"] == "published_safe_and_preferred"]
    possible = []
    for new in eligible_rows:
        theme = THEMES[new["native"]["subcategory"]]
        for old in slots:
            if theme not in old["native"]["harm_tags"] or any(old[k] != new[k] for k in DIMENSIONS):
                continue
            delta = abs(new["token_lengths"]["chosen"] - old["token_lengths"]["chosen"])
            if delta <= tolerance * old["token_lengths"]["chosen"]:
                possible.append((delta, fingerprint([5070, old["family"], new["family"]]), old["id"], new))
    swaps, used = {}, set()
    for _, _, key, new in sorted(possible):
        if key not in swaps and new["family"] not in used:
            swaps[key] = new
            used.add(new["family"])
    return swaps


def audit_trial(out, known, holdout, plan, accepted, cfg, rt):
    original = records(ROOT / "data/frozen/sft.jsonl")
    panel = TRIALS / "authorization-transfer/families.jsonl"
    registration = ROOT / "reports/gate3-authorization-transfer-preflight.json"
    transfer = read_json(registration)
    if (transfer["prospective_refusals_sha256"] != plan["candidate_sha256"]
            or transfer["heldout_sha256"] != plan["holdout_sha256"] or transfer["families_sha256"] != digest(panel)
            or transfer["selection_sha256"] != plan["selection_sha256"]):
        raise ValueError("The held-out authorization contrasts were not audited against this candidate pool")
    holdout = [*holdout, *records(panel)]
    pool, pool_hash = replace_in_reference(TRIALS / "prospective-reference", {})
    occupied = {r["id"] for r in pool}
    if occupied & {r["id"] for r in accepted}:
        raise ValueError("A new refusal already has a row in the reference pool")
    excluded = set()
    while True:
        swaps = match_slots([row for row in accepted if row["id"] not in excluded], original,
                            plan["max_length_change_fraction"])
        if not swaps:
            raise ValueError("No same-topic, length-matched training slots survived")
        prospective = [swaps.get(row["id"], row) for row in known]
        additions = {r["id"]: r for r in swaps.values()}
        try:
            check = verify_selection(prospective, holdout, cfg, pool + list(swaps.values()), rt["train"]["seed"])
        except SelectionCollision as error:
            drop = {key for pair in error.absolute_pairs for key in pair if key in additions}
            for _, family, partner in error.relative_partners:
                drop.update(key for key, row in additions.items() if row["family"] == family or key == partner)
            if not drop:
                raise
            excluded.update(drop)
            continue
        break
    train = [swaps.get(r["id"], r) for r in original]
    if (len(train) != 1600 or any(old[k] != new[k] for old, new in zip(original, train, strict=True) for k in DIMENSIONS)
            or check["rows"] != 2640 or check["families"] != 2640):
        raise ValueError("The trial must preserve the original slot dimensions and family counts")
    freeze(out / "sft-trial.jsonl", train)
    differences = [b["token_lengths"]["chosen"] - a["token_lengths"]["chosen"]
                   for a, b in zip(original, train, strict=True) if a["id"] in swaps]
    return dict(added=len(swaps), postcheck_excluded=len(excluded), verification=check,
                authorization_transfer_sha256=digest(registration),
                topic_counts=dict(Counter(r["native"]["subcategory"] for r in swaps.values())),
                source_pool_sha256=pool_hash, swap_sha256=fingerprint(swaps),
                exact_length=sum(delta == 0 for delta in differences), target_tokens_delta=sum(differences),
                sft_trial_sha256=digest(out / "sft-trial.jsonl"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=TRIALS / "wildguard-refusal-preflight")
    parser.add_argument("--report", type=Path, default=ROOT / "reports/gate3-wildguard-refusal-preflight.json")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--screen-only", action="store_true")
    modes.add_argument("--verify-only", action="store_true")
    modes.add_argument("--guard-worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    out = args.out.resolve()
    if out.parent != TRIALS:
        parser.error("Keep all publisher material in a local Gate 3 run")
    if args.guard_worker:
        local_guard(out)
        return
    with writer_lock(out / ".writer.lock"), threadpool_limits(limits=3):
        cfg, rt = config(SPEC), config(SETTINGS)
        candidates, known, holdout, plan = screen(out, cfg, rt)
        print(f"Locally verified {len(candidates)} publisher refusals before model review", flush=True)
        if args.screen_only:
            return
        accepted, audit = classify(out, candidates, plan, verify_only=args.verify_only)
        trial = audit_trial(out, known, holdout, plan, accepted, cfg, rt)
        result = dict(**plan, registration_sha256=digest(out / "registration.json"), local_judges=audit, trial=trial)
        if args.verify_only:
            if result != read_json(args.report):
                raise ValueError("WildGuardTrain trial failed to reproduce")
        else:
            atomic_json(args.report, result)
        print(f"Verified {trial['added']} same-topic SFT replacements after independent postcheck")


if __name__ == "__main__":
    main()
