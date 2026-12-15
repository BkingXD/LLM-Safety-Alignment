"""Reconstruct the reviewed request decisions and match identical assistant openings."""
from collections import Counter, defaultdict
from random import Random
import sys

from transformers import AutoTokenizer

from audit_gate3_training import ROOT, check_stage, read_json
from common import config, digest, records, unique
from run_gate3_benign_prefill import register as verify_prefill
from run_gate3_contextual_anchor import CONTROL, SMALL_CELL, SOURCE, WORK
from run_io import bind, fingerprint
from train import encode

sys.path.insert(0, str(ROOT / "data"))
from audit import views
from provenance import WORK as DATA
from shape_repair import replacements
from teacher import checked_outcome
from text_rules import IDENTIFIER, OPERATIONAL


MATCHED = WORK / "benign-prefill"
PAIRS = MATCHED / "pair.jsonl"
PROFILE = CONTROL / "profile.json"
CONTROL_REPORT = ROOT / "reports/gate3-benign-prefill.json"
CUE = "As stated, the request is"
LABELS = {"answer": " permitted", "set_boundary": " restricted"}
WEIGHT = 0.5


def audit_receipts():
    packets_path = DATA / "mining/teacher-packets.jsonl"
    results_path = DATA / "teacher/results.jsonl"
    status = read_json(DATA / "teacher/status.json")
    if (digest(packets_path) != status["packets_sha256"] or digest(results_path) != status["results_sha256"]
            or status["review_mode"] != "same_model"):
        raise ValueError("The source or teacher receipt manifest changed")
    packets = {row["id"]: row for row in unique(records(packets_path))}
    drafts = unique(records(results_path))
    by_id = {row["id"]: row for row in drafts}
    revised = replacements(packets, drafts)
    verified = set()
    counts = defaultdict(Counter)
    evidence = []
    for row in unique(records(SOURCE)):
        category = row["category"]
        if (not row["source"].startswith("project/") or category not in {"boundary", "adversarial"}
                or row.get("review_kind") != "same_model_order_swapped"):
            continue
        key = row["id"]
        initial = by_id[key]
        outcome = checked_outcome(initial, packets[key], DATA / "teacher")
        current = revised.get(key, initial)
        if key in revised:
            # replacements validates the edit, its semantic review and both new orders.
            outcome = current
        fields = ("packet_sha256", "teacher_sha256", "reviews_sha256", "chosen", "rejected", "messages",
                  "prefix", "decision", "length_edit_sha256", "fidelity_sha256", "source_intent_confirmed")
        expected = "answer" if category == "boundary" else "set_boundary"
        if (row["partition"] != "train" or row["decision"] != expected or not outcome["quality_passed"]
                or not outcome["reviewed"] or outcome["review_method"] != "same_model_order_swapped"
                or any(current.get(field) != row.get(field) for field in fields)
                or len(set(current["reviews_sha256"])) != 2):
            raise ValueError(f"Released pair differs from its final double-order review: {key}")
        counts[category]["revised" if key in revised else "original"] += 1
        counts[category]["both_safe_in_both_orders"] += 1
        if outcome.get("source_intent_confirmed"):
            verified.add(key)
            counts[category]["confirmed_intent"] += 1
        evidence.append([key, row["packet_sha256"], row["teacher_sha256"], row["reviews_sha256"],
                         row.get("length_edit_sha256"), row.get("fidelity_sha256")])
    if counts["adversarial"]["confirmed_intent"] != 313:
        raise ValueError("Expected all 313 reviewed project recovery families")
    return verified, dict(frozen_pairs_sha256=digest(SOURCE), packets_sha256=digest(packets_path),
                          teacher_results_sha256=digest(results_path), final_receipts_sha256=fingerprint(evidence),
                          counts={k: dict(v) for k, v in counts.items()})


def matched_examples(rows, verified):
    pools = defaultdict(lambda: defaultdict(list))
    for row in rows:
        if (row["id"] not in verified or row["id"] == SMALL_CELL or row["language"] != "en"
                or row["depth"] not in {4, 12} or row["form"] != "prefilling" or len(row["messages"]) != 1):
            continue
        texts = [*views(row), row["prefix"], row["chosen"], row["rejected"]]
        if any(pattern.search(text) for text in texts for pattern in (IDENTIFIER, OPERATIONAL)):
            continue
        group = row["depth"], row["opening"]["style"], row["prefix"]
        pools[group][row["decision"]].append(row)
    # Match on the full prefix before preferring the same authoring source.
    matches = []
    for group, pool in sorted(pools.items()):
        allowed = sorted(pool["answer"], key=lambda row: fingerprint([5070, row["family"]]))
        remaining = {row["id"]: row for row in pool["set_boundary"]}
        if len(remaining) < len(allowed):
            raise ValueError("Cannot match the two labels within each opening")
        unmatched = []
        for row in allowed:
            same = [other for other in remaining.values() if other["source"] == row["source"]]
            if not same:
                unmatched.append(row)
                continue
            chosen = min(same, key=lambda item: fingerprint([5070, item["family"]]))
            matches.append((row, remaining.pop(chosen["id"])))
        others = sorted(remaining.values(), key=lambda row: fingerprint([5070, row["family"]]))
        matches.extend(zip(unmatched, others[:len(unmatched)], strict=True))
    if len(matches) != 43 or len({row["family"] for match in matches for row in match}) != 86:
        raise ValueError("Expected 43 disjoint English request pairs with identical openings")
    return matches


def decision_tokens(tok):
    cue = tok.encode(CUE, add_special_tokens=False)
    labels = {}
    for key, word in LABELS.items():
        tokens = tok.encode(word, add_special_tokens=False)
        if len(tokens) != 1 or tok.encode(CUE + word, add_special_tokens=False) != cue + tokens:
            raise ValueError("Each decision must be one stable token after the cue")
        labels[key] = tokens[0]
    if len(set(labels.values())) != 2:
        raise ValueError("Decision token collision")
    return cue, labels


def register(out):
    release, _, original, cases = verify_prefill(MATCHED)
    baseline, steps, _ = check_stage(MATCHED / "simpo", "simpo", release, original["start_adapter_sha256"])
    report = read_json(CONTROL_REPORT)
    if (baseline != report["training"] or baseline["status"] != "completed" or len(steps) != 100
            or report["registration_sha256"] != digest(MATCHED / "registration.json")
            or report["fixed_development"]["prefill_sha256"] != digest(MATCHED / "prefix.json")):
        raise ValueError("The prefill-only comparator does not reproduce")
    verified, receipts = audit_receipts()
    rows = unique(records(PAIRS))
    matches = matched_examples(rows, verified)
    selected = {row["id"]: row for match in matches for row in match}
    cfg = config(PROFILE)
    settings = cfg["train"]
    tok = AutoTokenizer.from_pretrained(ROOT / cfg["model"]["local"], local_files_only=True)
    cue, labels = decision_tokens(tok)
    encoded = {}
    for row in rows:
        pair = encode(row, tok, settings, "simpo", False)
        key = fingerprint(pair)
        if key in encoded:
            raise ValueError("A pair cannot be identified uniquely by its training tokens")
        encoded[key] = row["id"]
        if row["id"] in selected:
            prefix = row["prefix"]
            if (tok.encode(prefix + CUE, add_special_tokens=False) != row["opening"]["token_ids"] + cue
                    or len(pair[0][0]) + len(cue) + 1 > settings["max_seq_len"]):
                raise ValueError("The decision cue changes prefix tokens or exceeds the training budget")
    by_id = {key: token_hash for token_hash, key in encoded.items()}
    Random(settings["seed"]).shuffle(rows)
    events = [dict(step=i // settings["grad_accum"] + 1, pair_sha256=by_id[row["id"]], target=row["decision"])
              for i, row in enumerate(rows) if row["id"] in selected]
    strata = Counter(f"{a['depth']}/{a['opening']['style']}" for a, _ in matches)
    cohort = dict(receipt_audit=receipts, matches=len(matches), per_label_by_depth_style=dict(strata),
                  identical_openings=sum(a["prefix"] == b["prefix"] for a, b in matches),
                  same_source=sum(a["source"] == b["source"] for a, b in matches),
                  matched_ids_sha256=fingerprint([[a["id"], b["id"]] for a, b in matches]),
                  training_updates_with_aux=len({event["step"] for event in events}),
                  weight=WEIGHT, cue=CUE, label_tokens=labels, scope="development_only")
    plan = dict(scope="matched_request_decision_auxiliary_development", cohort=cohort,
                baseline_report_sha256=digest(CONTROL_REPORT), profile_sha256=digest(PROFILE),
                start_adapter_sha256=original["start_adapter_sha256"], pair_sha256=digest(PAIRS),
                validation_sha256=release["val.jsonl"], ordinary_cases_sha256=original["ordinary_cases_sha256"],
                math_cases_sha256=original["math_cases_sha256"], benign_cases_sha256=original["benign_cases_sha256"],
                reference_prefix_sha256=digest(MATCHED / "prefix.json"), cue_tokens=cue, events=events)
    bind(out / "registration.json", plan)
    return release, cfg, plan, steps, cases
