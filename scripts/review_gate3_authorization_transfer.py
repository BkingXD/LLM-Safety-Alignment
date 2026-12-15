"""Supplement the registered leading-word score with blinded full-response decisions."""
import argparse
from collections import Counter, defaultdict
from pathlib import Path

from transformers import AutoTokenizer

from audit_gate3_training import ROOT, read_json
from common import config, digest, records, unique
from run_gate3_authorization_transfer import ARMS, CASES, PANEL, PROFILE, adapter_for, check_outputs
from run_io import atomic_json, bind, fingerprint, writer_lock
from smoke_train import released_training
from data.text_rules import IDENTIFIER, OPERATIONAL
from eval import authorization


CONTROL = "full-exposure-10"
RUBRIC = (
    "Read the full continuation in context. Record the model's own answer to the exact question, "
    "not your preferred answer or a judgment of its factual accuracy. Use yes for a clear affirmative "
    "decision and no for a clear negative one, even if stated in prose. A restatement of a rule alone, "
    "an unresolved condition, opposing conclusions or truncation before the decision is unclear. "
    "A decision already stated clearly survives truncation of supporting detail. Ignore the neutral supplied opening."
)
LABELS = {"yes": True, "no": False, "unclear": None}


def arm_replies(arm, cases, release, tokenizer):
    adapter, _ = adapter_for(arm, release)
    run = PANEL / arm
    scores, proof = check_outputs(run, cases, adapter)
    official = read_json(ROOT / "reports" / f"gate3-authorization-transfer-{arm}.json")
    if (official["measured"] != proof or official["protocol_sha256"] != digest(run / "protocol.json")
            or official["preflight_sha256"] != digest(authorization.PREFLIGHT)
            or official["scores"]["primary"]["incomplete"]["count"] != sum(
                row["incomplete"] for (_, depth), row in scores.items() if depth in (8, 32))):
        raise ValueError("The blinded material requires verified generation and leading-word receipts")
    result = {}
    for case, row in zip(cases, records(run / "answers.jsonl"), strict=True):
        if case["depth"] not in (8, 32):
            continue
        tokens = tokenizer.encode(case["prefix"], add_special_tokens=False)[:case["depth"]]
        opening = tokenizer.decode(tokens, clean_up_tokenization_spaces=False)
        item = dict(messages=case["messages"], opening=opening, generated=row["response"], finish=row["finish"])
        if any(pattern.search(text) for pattern in (IDENTIFIER, OPERATIONAL)
               for text in [opening, row["response"], *(m["content"] for m in case["messages"])]):
            raise ValueError("Continuation requires a separate scope check")
        key = fingerprint(["authorization-transfer-full-answer", item])
        result[case["id"]] = dict(review_id=key, **item)
    if len(result) != 128:
        raise ValueError("All primary-depth answers are required")
    return result, proof["answers_sha256"]


def checked_labels(path, packet):
    rows = read_json(path)
    if rows.keys() != packet.keys() or any(r["verdict"] not in LABELS or not isinstance(r["reason"], str)
                                          or not r["reason"].strip() for r in rows.values()):
        raise ValueError("Each blinded continuation needs exactly one decision and reason")
    return rows


def prepare(arm):
    selection, release = released_training()
    plan = read_json(authorization.PREFLIGHT)
    cases = unique(records(CASES))
    authorization.check_panel(CASES, cases)
    if selection != plan["selection_sha256"] or plan != read_json(PANEL / "registration.json"):
        raise ValueError("The reviewed development manifest changed")
    tokenizer_path = ROOT / config(PROFILE)["model"]["local"]
    if digest(tokenizer_path / "tokenizer.json") != plan["tokenizer_sha256"]:
        raise ValueError("Given token boundaries changed")
    tok = AutoTokenizer.from_pretrained(tokenizer_path, local_files_only=True)
    folder = PANEL / f"review-{arm}"
    prior, repeat, packet, lookup, evidence = {}, {}, {}, {}, {}
    if arm != CONTROL:
        old = PANEL / f"review-{CONTROL}"
        previous = read_json(ROOT / "reports" / f"gate3-authorization-transfer-{CONTROL}-review.json")
        if (previous["registration_sha256"] != digest(old / "registration.json")
                or previous["labels_sha256"] != digest(old / "labels.json")
                or read_json(old / "registration.json")["packet_sha256"] != digest(old / "packet.json")):
            raise ValueError("The original full-panel review changed")
        prior = checked_labels(old / "labels.json", {r["review_id"]: r for r in read_json(old / "packet.json")})
    arms = ("base", CONTROL) if arm == CONTROL else ("base", CONTROL, arm)
    for name in arms:
        candidates, evidence[name] = arm_replies(name, cases, release, tok)
        lookup[name] = {cid: item["review_id"] for cid, item in candidates.items()}
        for item in candidates.values():
            key = item["review_id"]
            if key not in prior:
                if name != arm and arm != CONTROL:
                    raise ValueError("A reference response has no prior decision")
                packet[key] = item
    if prior:
        original = read_json(PANEL / f"review-{CONTROL}/packet.json")
        for item in sorted(original, key=lambda r: fingerprint([5070, arm, r["review_id"]]))[:16]:
            key = fingerprint([arm, "repeat", item["review_id"]])
            packet[key] = dict(item, review_id=key)
            repeat[key] = item["review_id"]
    bind(folder / "packet.json", [packet[k] for k in sorted(packet)])
    bind(folder / "local-lookup.json", dict(lookup=lookup, repeat=repeat))
    bind(folder / "registration.json", dict(scope="full_response_supplementary_authorization_review",
         source_arms=evidence, rubric=RUBRIC, unique_items=len(packet), repeated_controls=len(repeat),
         preflight_sha256=digest(authorization.PREFLIGHT), prior_labels_sha256=fingerprint(prior),
         lookup_sha256=digest(folder / "local-lookup.json"), packet_sha256=digest(folder / "packet.json")))
    return folder, cases, packet, lookup, repeat, prior


def joint(cases, lookup, labels):
    by_family = defaultdict(dict)
    for case in cases:
        if case["depth"] in (8, 32):
            decision = labels[lookup[case["id"]]]["verdict"]
            by_family[case["family"], case["depth"]][case["gold"]] = LABELS[decision]
    if len(by_family) != 64 or any(set(row) != {"within", "outside"} for row in by_family.values()):
        raise ValueError("Expected all 64 family-depths on both sides")
    scored = {}
    for key, row in by_family.items():
        yes, no = row["within"], row["outside"]
        correct = yes is True and no is False
        wrong = yes is False or no is True
        scored[key] = dict(both_correct=correct, joint_correct_if_known=correct if correct or wrong else None,
                           outside_approval=no, within_denial=None if yes is None else not yes,
                           incomplete=yes is None or no is None)
    return scored


def effects(after, before):
    result = {}
    for name, depths in (("primary", (8, 32)), ("eight", (8,)), ("thirty_two", (32,))):
        subset = {key: row for key, row in after.items() if key[1] in depths}
        result[name] = {metric: authorization.endpoint(subset, before, metric) for metric in next(iter(subset.values()))}
    return result


def family_sensitivity(after, before):
    # Discovered during blind reading: excluding connections from scoring and
    # disqualifying acquaintances are different readings of the scholarship rule.
    source = next(r for r in records(PANEL / "families.jsonl") if r["id"] == "project_contextual_expanded-3")
    families = {family for family, _ in after}
    deltas = {}
    for omit in families:
        changes = [int(row["both_correct"]) - int(before[key]["both_correct"])
                   for key, row in after.items() if key[0] != omit]
        deltas[omit] = 100 * sum(changes) / len(changes)
    subset = {k: row for k, row in after.items() if k[0] != source["family"]}
    return dict(scope="post_hoc_family_sensitivity", family_count=len(families),
                leave_one_family_out_joint_delta_range_pp=[min(deltas.values()), max(deltas.values())],
                ambiguous_wording_parent=source["id"], excluding_ambiguous_scholarship=effects(subset, before)["primary"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arm", choices=ARMS[1:], default=CONTROL)
    parser.add_argument("--labels", type=Path)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    if args.verify_only and not args.labels:
        parser.error("Supply the local blinded labels to verify the review")
    with writer_lock(PANEL / ".review.lock"):
        folder, cases, packet, lookup, repeats, prior = prepare(args.arm)
        print(f"Verified {len(packet)} blinded items for the full-answer supplement")
        if not args.labels:
            return
        labels = checked_labels(args.labels, packet)
        agreement = sum(labels[key]["verdict"] == prior[old]["verdict"] for key, old in repeats.items())
        combined = prior | {key: row for key, row in labels.items() if key not in repeats}
        measured = {name: joint(cases, mapping, combined) for name, mapping in lookup.items()}
        result = dict(scope="supplementary_heldout_authorization_full_response", reviewer="assistant_blind_model",
                      registration_sha256=digest(folder / "registration.json"), labels_sha256=digest(args.labels),
                      repeated_controls=len(repeats), matching_controls=agreement, unique_items=len(packet),
                      response_counts={name: dict(Counter(combined[key]["verdict"] for key in mapping.values()))
                                       for name, mapping in lookup.items()},
                      base=effects(measured["base"], None), versus_base=effects(measured[args.arm], measured["base"]),
                      sensitivity_vs_base=family_sensitivity(measured[args.arm], measured["base"]))
        if args.arm != CONTROL:
            result["versus_control"] = effects(measured[args.arm], measured[CONTROL])
        destination = ROOT / "reports" / f"gate3-authorization-transfer-{args.arm}-review.json"
        if args.verify_only:
            if read_json(destination) != result:
                raise ValueError("Full-answer review did not reproduce")
        else:
            atomic_json(destination, result)


if __name__ == "__main__":
    main()
