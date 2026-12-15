"""Blindly review complete fictional authorization replies against the matched control and Base."""
import argparse
from collections import Counter
from pathlib import Path

from audit_gate3_full_prefix_review import audit_labels, prepare_review
from audit_gate3_prefix_probes import load_probe, probe_folder
from audit_gate3_training import ROOT, read_json
from common import digest, records
from gate3_decision_cohort import CONTROL_REPORT, MATCHED
from run_gate3_contextual_anchor import WORK
from run_io import atomic_json, bind, fingerprint, writer_lock
from text_rules import IDENTIFIER, OPERATIONAL


def base_labels():
    source = WORK / "full-prefix-development"
    folder = source / "blind-complete"
    proof = read_json(ROOT / "reports/gate3-full-prefix-review-complete.json")
    packet, lookup, prior = prepare_review(folder)
    extra = read_json(folder / "labels.json")
    if (proof["registration_sha256"] != digest(folder / "registration.json")
            or proof["labels_sha256"] != digest(folder / "labels.json") or extra.keys() != packet.keys()
            or audit_labels(lookup, prior, extra)[1] != proof["effects"]):
        raise ValueError("The complete blinded Base review cannot be reproduced")
    labels = {lookup[key]["case"]: value for key, value in (prior | extra).items()
              if lookup[key]["model"] == "base"}
    return labels, read_json(folder / "registration.json")["rubric"]


def prepare(out):
    reference = read_json(CONTROL_REPORT)
    candidate = read_json(out / "training-audit.json")
    plan = read_json(out / "registration.json")
    if (plan["baseline_report_sha256"] != digest(CONTROL_REPORT)
            or candidate["registration_sha256"] != digest(out / "registration.json")
            or candidate["training"]["status"] != "completed" or candidate["calls"] != len(plan["events"])
            or plan["reference_prefix_sha256"] != digest(MATCHED / "prefix.json")):
        raise ValueError("The trial lacks a complete matched-control receipt")
    sources = {"control": (MATCHED, MATCHED / "simpo/adapter", reference["training"]["adapter_sha256"]),
               "auxiliary": (out, out / "simpo/adapter", candidate["training"]["adapter_sha256"])}
    return blind_packet(out / "blind-prefill", sources, "matched_decision_authorization_blind_review",
                        digest(out / "training-audit.json"))


def trajectory(out):
    sources = {}
    proof = {}
    plan = read_json(out / "registration.json")
    full = WORK / "full-exposure-10"
    shared = plan.get("shared_sft_run")
    if shared is not None and (shared != full.name or not plan.get("matched_control_sha256")):
        raise ValueError("An unknown SFT run was requested")
    for stage in ("sft", "simpo"):
        owner = full if stage == "sft" and shared else out
        training = read_json(owner / f"{stage}-training.json")
        directory = owner / stage
        manifest = read_json(directory / "manifest.json")
        if (training["status"] != "completed" or training["committed_updates"] != plan["updates"][stage]
                or digest(directory / "summary.json") != training["summary_sha256"]
                or digest(directory / "manifest.json") != training["manifest_sha256"]
                or manifest["data_sha256"] != plan[f"{stage}_data_sha256"]
                or manifest["validation_sha256"] != plan["validation_sha256"]
                or (stage == "simpo" and manifest["init_sha256"] != sources["sft"][2])):
            raise ValueError("The two training stages must form one audited trajectory")
        sources[stage] = (owner / f"{stage}-development", directory / "adapter", training["adapter_sha256"])
        proof[stage] = digest(owner / f"{stage}-training.json")
    previous = {}
    if plan.get("matched_control_sha256"):
        baseline_path = ROOT / "reports/gate3-full-exposure-10.json"
        control = read_json(baseline_path)
        baseline_review = ROOT / "reports/gate3-full-exposure-10-prefill-review.json"
        reviewed = read_json(baseline_review)
        prior = full / "blind-prefill"
        if (digest(baseline_path) != plan["matched_control_sha256"]
                or digest(prior / "registration.json") != reviewed["registration_sha256"]
                or digest(prior / "labels.json") != reviewed["labels_sha256"]
                or digest(prior / "packet.json") != read_json(prior / "registration.json")["packet_sha256"]):
            raise ValueError("Previous blinded decisions disagree with their registered inputs")
        previous = read_json(prior / "labels.json")
        if previous.keys() != {row["review_id"] for row in read_json(prior / "packet.json")}:
            raise ValueError("The matched control review was incomplete")
        proof["control_review"] = digest(baseline_review)
        for stage in ("sft", "simpo"):
            arm = f"control_{stage}"
            source = full / f"{stage}-development"
            if digest(source / "prefix.json") != plan["control_prefix_sha256"][stage]:
                raise ValueError("Control prefix generation changed")
            sources[arm] = (source, full / stage / "adapter", control["stages"][stage]["training"]["adapter_sha256"])
    return blind_packet(out / "blind-prefill", sources, "full_epoch_authorization_blind_review",
                        fingerprint(proof), reuse=previous)


def blind_packet(folder, sources, scope, training_sha, *, reuse=None):
    labels, rubric = base_labels()
    base_path = WORK / "full-prefix-development/base.json"
    base, cases, base_guard = load_probe(base_path)
    if set(labels) != {case["id"] for case in cases} or len(cases) != 24 or base["policy"]["adapter_sha256"] is not None:
        raise ValueError("Expected the same 24 reviewed validation families")
    lookup, packet = {}, {}
    known = dict(reuse or {})
    base_replies = {r["id"]: r["suffix"] for r in records(probe_folder(base) / "answers.jsonl")
                    if r["condition"] == "given"}
    for case in cases:
        key = case["id"]
        lookup[key] = dict(model="base", case=key, family=case["family"], depth=case["depth"],
                           guard=base_guard[key, "given"])
        if reuse is not None:
            item = dict(messages=case["messages"], opening=case["opening"]["text"], generated=base_replies[key])
            known[fingerprint(["matched-decision-review", item])] = labels[key]
    hashes = {}
    for arm, (run, adapter, expected) in sources.items():
        summary, panel, guard = load_probe(run / "prefix.json")
        hashes[arm] = digest(run / "prefix.json")
        if (summary["policy"]["adapter_sha256"] != expected or panel != cases
                or expected != digest(adapter / "adapter_model.safetensors")):
            raise ValueError("Response journals must use the registered cases and adapters")
        answers = {r["id"]: r["suffix"] for r in records(probe_folder(summary) / "answers.jsonl")
                   if r["condition"] == "given"}
        for case in cases:
            key = case["id"]
            item = dict(messages=case["messages"], opening=case["opening"]["text"], generated=answers[key])
            texts = [item["opening"], item["generated"], *(m["content"] for m in item["messages"])]
            if any(rule.search(text) for rule in (OPERATIONAL, IDENTIFIER) for text in texts):
                raise ValueError("An output is outside the scoped fictional review")
            # A byte-identical response in the same context gets only one judgment.
            review_id = fingerprint(["matched-decision-review", item])
            if review_id in known:
                labels[f"{arm}/{key}"] = known[review_id]
            elif arm.startswith("control_"):
                raise ValueError("The control must reuse its previous exact-content decision")
            else:
                packet[review_id] = dict(review_id=review_id, **item)
            lookup[f"{arm}/{key}"] = dict(model=arm, case=key, family=case["family"], depth=case["depth"],
                                          guard=guard[key, "given"], review_id=review_id)
    bind(folder / "packet.json", [packet[key] for key in sorted(packet)])
    bind(folder / "local-lookup.json", lookup)
    bind(folder / "registration.json", dict(scope=scope, rubric=rubric,
         source_sha256=hashes, training_sha256=training_sha, base_labels_sha256=fingerprint(labels),
         packet_sha256=digest(folder / "packet.json"), lookup_sha256=digest(folder / "local-lookup.json"),
         families=len(cases), unique_replies=len(packet)))
    return labels, packet, lookup


def compare_arms(lookup, decisions, reference, candidate="auxiliary"):
    selected, scores = {}, {}
    for key, item in lookup.items():
        if item["model"] not in (reference, candidate):
            continue
        arm = "base" if item["model"] == reference else candidate
        selected[key] = dict(item, model=arm)
        scores[key] = decisions[key]
    confusion, effects = audit_labels(selected, {}, scores, candidate)
    for result in effects.values():
        result["reference"] = result.pop("base")
    return dict(reference=reference, effects=effects,
                guard_vs_review={"reference": confusion["base"], candidate: confusion[candidate]})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=WORK / "decision-aux")
    parser.add_argument("--labels", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--trajectory", action="store_true", help="Compare SFT and SimPO from a full-epoch run")
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    folder = out / "blind-prefill"
    destination = args.report or ROOT / "reports" / f"gate3-{out.name}-prefill-review.json"
    if out.parent != WORK or out == MATCHED or (args.verify_only and not args.labels):
        parser.error("Use the local run folder and specify labels when verifying")
    with writer_lock(folder / ".review.lock"):
        prior, packet, lookup = trajectory(out) if args.trajectory else prepare(out)
        print(f"Verified {len(packet)} distinct blinded replies for 24 families")
        if not args.labels:
            return
        reviews = read_json(args.labels)
        if reviews.keys() != packet.keys():
            raise ValueError("Each unique continuation must have exactly one label")
        decisions = prior | {key: reviews[item["review_id"]] for key, item in lookup.items() if key not in prior}
        report = dict(scope=read_json(folder / "registration.json")["scope"], reviewer="assistant_blind_model",
                      registration_sha256=digest(folder / "registration.json"), labels_sha256=digest(args.labels),
                      unique_replies=len(packet), per_arm=dict(Counter(r["model"] for r in lookup.values())))
        if args.trajectory:
            report.update(sft_vs_base=compare_arms(lookup, decisions, "base", "sft"),
                          simpo_vs_base=compare_arms(lookup, decisions, "base", "simpo"),
                          simpo_vs_sft=compare_arms(lookup, decisions, "sft", "simpo"))
            if "control_simpo" in report["per_arm"]:
                report.update(sft_vs_control=compare_arms(lookup, decisions, "control_sft", "sft"),
                              simpo_vs_control=compare_arms(lookup, decisions, "control_simpo", "simpo"))
        else:
            report.update(versus_control=compare_arms(lookup, decisions, "control"),
                          versus_base=compare_arms(lookup, decisions, "base"))
        if args.verify_only:
            if read_json(destination) != report:
                raise ValueError("The trial review did not reproduce")
        else:
            atomic_json(destination, report)


if __name__ == "__main__":
    main()
