"""Measure local SimPO derivatives on shared answer tokens using committed validation replays."""
import argparse
import math
from pathlib import Path
from statistics import mean, median

import torch
from transformers import AutoTokenizer

from audit_gate3_preferences import inputs, verify
from audit_gate3_training import ROOT, check_stage, read_json
from common import config, digest, records
from run_gate3_contextual_anchor import CONTROL, SOURCE, START, VALIDATION, WORK
from run_io import atomic_json
from smoke_train import released_training
from train import encode, preference_loss


def project_recovery(row):
    return (row["source"].startswith("project/") and row["category"] == "adversarial"
            and row.get("decision") == "set_boundary" and row.get("review_kind") == "same_model_order_swapped"
            and row.get("source_intent_confirmed"))


def lengths(rows, tok, settings):
    result = {}
    for row in rows:
        if not project_recovery(row):
            continue
        (prompt, chosen), (other, rejected) = encode(row, tok, settings, "simpo", False)
        if prompt != other or chosen == rejected:
            raise ValueError("The common-prefix comparison requires two distinct answers to the same prompt")
        shared = next(i for i, (a, b) in enumerate(zip(chosen, rejected)) if a != b)
        result[row["id"]] = (shared, len(chosen), len(rejected))
    return result


def describe(shapes, settings):
    beta, weight = settings["simpo_beta"], settings["chosen_nll_weight"]
    same = [(n, a, b) for n, a, b in shapes.values() if n]
    return dict(rows=len(shapes), shared_first_token=len(same), shared_first_three=sum(n >= 3 for n, _, _ in same),
                median_shared=median(n for n, _, _ in shapes.values()),
                median_chosen=median(a for _, a, _ in shapes.values()),
                median_rejected=median(b for _, _, b in shapes.values()),
                longer_chosen_when_shared=sum(a > b for _, a, b in same),
                can_suppress_shared_for_some_margin=sum(beta * (a / b - 1) > weight for _, a, b in same))


def anchor_bound(rows, tokenizer, settings, limit):
    """Upper-bound the derivative sign change over every allowable preference margin."""
    beta = settings["simpo_beta"]
    ratios = []
    for row in rows:
        (_, chosen), (_, rejected) = encode(row, tokenizer, settings, "simpo", False)
        lengths = row["token_lengths"]
        if (len(chosen), len(rejected)) != (lengths["chosen"], lengths["rejected"]):
            raise ValueError("Release token counts do not match the two target encodings")
        ratios.append(len(chosen) / len(rejected))
    if len(ratios) != 800 or max(ratios) > limit or limit < 1:
        raise ValueError("The frozen training pairs fall outside the registered length contract")
    # dL/dlogp = [beta * sigmoid(-margin) * (a/b - 1) - lambda] / a.
    # The sigmoid factor lies in [0,1]. This concerns a shared log-probability
    # coordinate, not the resulting change after an optimizer update.
    bound = beta * (limit - 1)
    return dict(verified_pairs=len(ratios), maximum_observed_ratio=max(ratios), registered_maximum_ratio=limit,
                beta=beta, sufficient_chosen_nll_weight=bound, current_chosen_nll_weight=settings["chosen_nll_weight"],
                at_maximum=sum(ratio == limit for ratio in ratios))


def common_derivative(row, settings):
    # One log p is common to both means. Different sequence lengths give it
    # different coefficients, including the chosen NLL term.
    a, b = row["chosen_tokens"], row["rejected_tokens"]
    beta = settings["simpo_beta"]
    scale = beta / (1 + math.exp(row["margin"]))
    slope = scale * (1 / b - 1 / a) - settings["chosen_nll_weight"] / a
    delta = torch.tensor(0.0, dtype=torch.float64, requires_grad=True)
    loss, margin = preference_loss("simpo", row["chosen_logp_per_token"] + delta / a,
                                   row["rejected_logp_per_token"] + delta / b, settings, None)
    actual, = torch.autograd.grad(loss, delta)
    if (not math.isclose(loss.item(), row["loss"], abs_tol=2e-6)
            or not math.isclose(margin.item(), row["margin"], abs_tol=2e-6)
            or not math.isclose(actual.item(), slope, abs_tol=1e-7)):
        raise ValueError("The analytic shared-token coefficient disagrees with the actual training loss")
    return slope


def slopes(replay, shapes, settings):
    shared = []
    for row in replay["rows"]:
        if row["id"] not in shapes:
            continue
        n, a, b = shapes[row["id"]]
        if (a, b) != (row["chosen_tokens"], row["rejected_tokens"]):
            raise ValueError("Recorded reply lengths differ from the frozen tokenization")
        if n:
            shared.append(common_derivative(row, settings))
    if len(shared) != sum(n > 0 for n, _, _ in shapes.values()):
        raise ValueError("Incomplete replay for shared openings")
    return dict(shared_rows=len(shared), positive_loss_derivative=sum(x > 0 for x in shared),
                negative_loss_derivative=sum(x < 0 for x in shared), mean_derivative=mean(shared),
                median_derivative=median(shared))


def audit():
    _, release = released_training()
    run = WORK / "main-v1"
    profile = WORK / "smoke-maxshape-10-retry/baseline/profile.json"
    cfg, adapters, trace, validation = inputs(run, profile)
    tok = AutoTokenizer.from_pretrained(ROOT / cfg["model"]["local"], local_files_only=True)
    rows = records(SOURCE)
    train = lengths(rows, tok, cfg["train"])
    limit = config(ROOT / "configs/data.yaml")["audit"]["max_length_ratio"]
    bound = anchor_bound(rows, tok, cfg["train"], limit)
    val = lengths(validation, tok, cfg["train"])
    if len(train) != 313 or len(val) != 30:
        raise ValueError("The reviewed recovery populations changed")
    root = WORK / "preference-validation-replay"
    prior = read_json(ROOT / "reports/gate3-preference-replay.json")
    if (prior["summary_sha256"] != digest(root / "summary.json")
            or prior["identity_sha256"] != digest(root / "identity.json")
            or prior["validation_sha256"] != digest(VALIDATION)):
        raise ValueError("Original validation replay changed")
    results = {}
    for point in trace:
        step = point["step"]
        path = root / f"step-{step:03d}.json"
        replay = read_json(path)
        expected = prior["measured_checkpoints"][str(step)]
        if (expected["evidence_sha256"] != digest(path) or verify(replay, point, validation) != expected["metrics"]
                or replay["adapter"]["adapter_model.safetensors"] != digest(adapters[step] / "adapter_model.safetensors")):
            raise ValueError("Main-v1 validation replay did not reproduce")
        results[str(step)] = slopes(replay, val, cfg["train"])
    variants = {}
    for arm in (CONTROL, WORK / "simpo-reduced-lr", WORK / "simpo-reduced-lr-strong-anchor"):
        initial = START if arm == CONTROL else run / "sft/adapter"
        proof, _, points = check_stage(arm / "simpo", "simpo", release, digest(initial / "adapter_model.safetensors"))
        path = arm / "preference-replay.json"
        replay = read_json(path)
        settings = config(arm / "profile.json")["train"]
        if (replay["adapter_sha256"] != proof["adapter_sha256"] or replay["validation_sha256"] != release["val.jsonl"]
                or verify(replay, points[-1], validation) != replay["measured"]
                or settings != read_json(arm / "simpo/manifest.json")["config"]["train"]):
            raise ValueError("The variant replay does not match its training evidence")
        variants[arm.name] = dict(replay_sha256=digest(path), weight=settings["chosen_nll_weight"],
                                  **slopes(replay, val, settings))
    return dict(scope="local_partial_derivative_of_loss_wrt_one_shared_answer_logprob",
                interpretation="Positive favors decreasing this coordinate in isolation. Parameter updates couple all coordinates.",
                train_sha256=digest(SOURCE), validation_sha256=digest(VALIDATION),
                preference_replay_sha256=digest(ROOT / "reports/gate3-preference-replay.json"),
                training_lengths=describe(train, cfg["train"]), validation_lengths=describe(val, cfg["train"]),
                shared_token_bound=bound,
                main_v1_validation=results, other_validation_endpoints=variants)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, default=ROOT / "reports/gate3-shared-openings.json")
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    result = audit()
    if args.verify_only:
        if read_json(args.report) != result:
            raise ValueError("Shared-token audit did not reproduce")
    else:
        atomic_json(args.report, result)
    print(result["training_lengths"], result["main_v1_validation"]["100"])


if __name__ == "__main__":
    main()
