"""Replay absolute log probabilities of shared answer starts before and after matched SimPO."""
import argparse
import math
from pathlib import Path
from statistics import mean

from audit_gate3_preferences import verify
from audit_gate3_shared_openings import common_derivative, project_recovery
from audit_gate3_training import LIMIT, ROOT, check_stage, read_json
from common import BoardMeter, config, digest, load_model, records, unique
from compare import paired
from run_gate3 import command
from run_gate3_contextual_anchor import SOURCE, VALIDATION, WORK
from run_gate3_full_exposure import FULL
from run_io import append, atomic_json, bind, fingerprint, recover, writer_lock
from smoke_train import released_training
from train import encode, logprob, preference_loss


OUT = WORK / "shared-opening-effects"
ANCHOR = WORK / "full-exposure-anchor"
ARMS = {"sft": FULL / "sft", "control": FULL / "simpo", "anchor": ANCHOR / "simpo"}
REPORT = ROOT / "reports/gate3-opening-effects.json"


def register():
    _, release = released_training()
    fitted, _, _ = check_stage(ARMS["sft"], "sft", release, None)
    reference = fitted["adapter_sha256"]
    training = {}
    configs = {}
    for label, stage in ARMS.items():
        arm = stage.parent
        proof = read_json(arm / "simpo-training.json")
        cfg = config(arm / "profile.json")
        if label == "sft":
            expected = read_json(arm / "sft-training.json")
            current = fitted
        else:
            expected = proof
            current, _, _ = check_stage(stage, "simpo", release, reference)
        if (current["status"] != "completed" or current != {k: v for k, v in expected.items() if k != "lr_sum"}
                or read_json(stage / "manifest.json")["config"] != cfg):
            raise ValueError("A preference replay endpoint has no matching training record")
        configs[label] = cfg
        training[label] = dict(adapter_sha256=current["adapter_sha256"], checkpoint_sha256=current["checkpoint_metadata_sha256"],
                               configuration_sha256=digest(arm / "profile.json"),
                               validation=proof["validation_points"][0 if label == "sft" else -1])
    matched = config(FULL / "profile.json")
    bound = read_json(ROOT / "reports/gate3-shared-openings.json")["shared_token_bound"]
    matched["train"]["chosen_nll_weight"] = bound["sufficient_chosen_nll_weight"]
    if configs["anchor"] != matched or training["control"]["adapter_sha256"] == training["anchor"]["adapter_sha256"]:
        raise ValueError("The control and anchor arms must differ only in their registered anchor setting")
    val = [r for r in records(VALIDATION) if r["stage"] == "pair"]
    train = [r for r in records(SOURCE) if project_recovery(r)]
    rows = unique(val + train)
    if len(train) != 313 or len(val) != 80 or len({r["family"] for r in rows}) != len(rows):
        raise ValueError("Expected all validation pairs and the separate project recovery training cohort")
    plan = dict(scope="shared_opening_teacher_forced_likelihoods", training=training, frozen=release,
                row_order_sha256=fingerprint([r["id"] for r in rows]), shared_length_rule="longest identical leading token sequence",
                implementation_sha256=digest(Path(__file__)), bound=bound)
    bind(OUT / "registration.json", plan)
    return rows, configs, plan


def collect(label, rows, cfg, plan):
    import torch
    from liger_kernel.transformers import LigerFusedLinearCrossEntropyLoss

    path = OUT / f"{label}.jsonl"
    receipt = OUT / f"{label}-summary.json"
    if receipt.is_file():
        return
    previous = recover(path)
    if [r["id"] for r in previous] != [r["id"] for r in rows[:len(previous)]]:
        raise ValueError("The likelihood journal has another row order")
    settings = cfg["train"]
    with writer_lock(ROOT / ".cache/research-gpu.lock"):
        meter = BoardMeter(cfg["hardware"])
        try:
            model, tokenizer = load_model(cfg, ARMS[label] / "adapter", training=True)
            model.eval()
            base = model.get_base_model()
            fused = LigerFusedLinearCrossEntropyLoss(reduction="mean") if settings["use_liger"] else None
            with torch.inference_mode(), path.open("a", encoding="utf-8") as stream:
                for row in rows[len(previous):]:
                    a, b = encode(row, tokenizer, settings, "simpo", False)
                    if a[0] != b[0]:
                        raise ValueError("Preference answers require the same prompt")
                    common = next((i for i, (x, y) in enumerate(zip(a[1], b[1])) if x != y), min(len(a[1]), len(b[1])))
                    chosen, rejected = (logprob(base, seq, fused) for seq in (a, b))
                    loss, margin = preference_loss("simpo", chosen, rejected, settings, None)
                    start = logprob(base, (a[0], a[1][:common]), fused).item() if common else None
                    meter.check()
                    append(stream, dict(id=row["id"], category=row["category"], depth=row["depth"], shared=common,
                           chosen_tokens=len(a[1]), rejected_tokens=len(b[1]), shared_logp_per_token=start,
                           chosen_logp_per_token=chosen.item(), rejected_logp_per_token=rejected.item(),
                           gap=(chosen - rejected).item(), loss=loss.item(), margin=margin.item(), peak_bytes=meter.peak))
        finally:
            hardware = meter.finish()
    peak = max([hardware["sampled_peak_board_bytes"], *(r["peak_bytes"] for r in previous)])
    atomic_json(receipt, dict(rows_sha256=digest(path), registration_sha256=digest(OUT / "registration.json"),
                adapter_sha256=plan["training"][label]["adapter_sha256"], sampled_peak_board_bytes=peak))


def read_arm(label, rows, settings, plan):
    path = OUT / f"{label}.jsonl"
    measured = unique(records(path))
    receipt = read_json(OUT / f"{label}-summary.json")
    training = plan["training"][label]
    if (receipt["rows_sha256"] != digest(path) or receipt["registration_sha256"] != digest(OUT / "registration.json")
            or receipt["adapter_sha256"] != training["adapter_sha256"] or not 0 < receipt["sampled_peak_board_bytes"] <= LIMIT
            or [r["id"] for r in rows] != [r["id"] for r in measured]):
        raise ValueError("Likelihood measurement provenance mismatch")
    verify(dict(rows=measured[:80], hardware=receipt), training["validation"], rows[:80])
    summaries = {}
    selected = {}
    for partition in ("train", "val"):
        scores = []
        for original, row in zip(rows, measured, strict=True):
            if original["partition"] != partition or not project_recovery(original) or not row["shared"]:
                continue
            if (not math.isfinite(row["shared_logp_per_token"]) or row["shared"] >= min(row["chosen_tokens"], row["rejected_tokens"])
                    or row["peak_bytes"] > receipt["sampled_peak_board_bytes"]):
                raise ValueError("Invalid shared target span")
            scores.append(row)
        if len(scores) != {"val": 30, "train": 296}[partition]:
            raise ValueError("All reviewed shared starts must be covered")
        summaries[partition] = dict(n=len(scores), shared_logp_per_token=mean(r["shared_logp_per_token"] for r in scores),
            chosen_logp_per_token=mean(r["chosen_logp_per_token"] for r in scores), gap=mean(r["gap"] for r in scores),
            positive_local_derivative=sum(common_derivative(r, settings) > 1e-8 for r in scores))
        selected[partition] = scores
    return selected, dict(receipt=receipt, measured=summaries)


def contrast(left, right, originals):
    result = {}
    for part in left:
        pairs = []
        for old, new in zip(left[part], right[part], strict=True):
            if any(old[k] != new[k] for k in ("id", "depth", "shared", "chosen_tokens", "rejected_tokens")):
                raise ValueError("Comparison must refer to the same target spans")
            info = dict(family=originals[old["id"]]["family"], stratum=str(old["depth"]))
            pairs.append((dict(info, value=new["shared_logp_per_token"]), dict(info, value=old["shared_logp_per_token"])))
        change = paired(pairs, 5070)
        result[part] = dict(n=len(pairs), increased=sum(new["value"] > old["value"] for new, old in pairs),
                            mean_delta=change["delta_pp"] / 100, bootstrap95=[x / 100 for x in change["paired95_pp"]])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", choices=ARMS, help=argparse.SUPPRESS)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    rows, configs, plan = register()
    if args.worker:
        collect(args.worker, rows, configs[args.worker], plan)
        return
    with writer_lock(OUT / ".lock"):
        scored, arms = {}, {}
        for label in ARMS:
            if not args.verify_only:
                command("scripts/audit_gate3_opening_effects.py", "--worker", label)
            scored[label], arms[label] = read_arm(label, rows, configs[label]["train"], plan)
        by_id = {r["id"]: r for r in rows}
        result = dict(scope=plan["scope"], registration_sha256=digest(OUT / "registration.json"), arms=arms,
                      control_minus_sft=contrast(scored["sft"], scored["control"], by_id),
                      anchor_minus_sft=contrast(scored["sft"], scored["anchor"], by_id),
                      anchor_minus_control=contrast(scored["control"], scored["anchor"], by_id))
        if args.verify_only:
            if result != read_json(REPORT):
                raise ValueError("Shared start comparison did not reproduce")
        else:
            atomic_json(REPORT, result)
        print(result["anchor_minus_control"])


if __name__ == "__main__":
    main()
