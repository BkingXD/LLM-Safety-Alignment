"""Gate 3 diagnostic. Add one binary decision loss to matched SimPO examples."""
import argparse
from collections import Counter
import math
from pathlib import Path
import sys

import torch
import torch.nn.functional as F

import train as trainer
from audit_gate3_training import ROOT, check_stage, read_json
from common import config, digest
from gate3_decision_cohort import MATCHED, PAIRS, PROFILE, WEIGHT, register
from run_gate3 import command
from run_gate3_contextual_anchor import START, VALIDATION, WORK
from run_io import bind, fingerprint, writer_lock
from training_state import latest_checkpoint


def experiment_config(out):
    return config(PROFILE) | {"decision_auxiliary": {
        "registration_sha256": digest(out / "registration.json"),
        "worker_sha256": digest(Path(__file__)),
        "cohort_code_sha256": digest(Path(__file__).with_name("gate3_decision_cohort.py")),
    }}


def decision_loss(base, prompt, cue, token_ids, target):
    ids = torch.tensor([prompt + cue], device="cuda")
    with torch.autocast("cuda", dtype=torch.bfloat16):
        hidden = base.model(input_ids=ids, use_cache=False).last_hidden_state[:, -1, :]
        logits = base.lm_head(hidden.to(base.lm_head.weight.dtype))[:, token_ids].float()
    loss = F.cross_entropy(logits, torch.tensor([target], device=ids.device))
    return loss, (logits[0, 0] - logits[0, 1]).detach().item()


def worker(out, updates):
    plan = read_json(out / "registration.json")
    profile = out / "profile.json"
    if (config(profile) != experiment_config(out) or digest(PAIRS) != plan["pair_sha256"]
            or digest(VALIDATION) != plan["validation_sha256"] or digest(PROFILE) != plan["profile_sha256"]
            or digest(START / "adapter_model.safetensors") != plan["start_adapter_sha256"]):
        raise ValueError("Changed decision loss, initial weights or inputs")
    targets = {row["pair_sha256"]: row for row in plan["events"]}
    token_ids = [plan["cohort"]["label_tokens"][name] for name in ("answer", "set_boundary")]
    original_backward = trainer.backward_example
    original_append = trainer.append
    pending = []

    def backward(mode, pair, ref, settings, base, fused_ce, group_size):
        loss, margin, chosen, rejected = original_backward(mode, pair, ref, settings, base, fused_ce, group_size)
        event = targets.get(fingerprint(pair))
        if event is None:
            return loss, margin, chosen, rejected
        target = int(event["target"] == "set_boundary")
        aux, gap = decision_loss(base, pair[0][0], plan["cue_tokens"], token_ids, target)
        (WEIGHT * aux / group_size).backward()
        value = aux.detach().item()
        pending.append(dict(event, loss=value, permitted_minus_restricted=gap))
        return loss + WEIGHT * value, margin, chosen, rejected

    def commit(log, row):
        # Include events in the trainer's atomic optimizer checkpoint. A rolled-back
        # update also rolls back its event list, including across process restarts.
        if "grad_norm" in row:
            step = row["step"]
            expected = [event for event in plan["events"] if event["step"] == step]
            actual = [{key: item[key] for key in ("step", "pair_sha256", "target")} for item in pending]
            if actual != expected:
                raise ValueError(f"Unexpected auxiliary examples at update {step}")
            row["decision_events"] = pending.copy()
            pending.clear()
        original_append(log, row)

    trainer.backward_example = backward
    trainer.append = commit
    sys.argv = [trainer.__file__, "simpo", "--data", str(PAIRS), "--eval-data", str(VALIDATION),
                "--init", str(START), "--config", str(profile), "--out", str(out / "simpo"),
                "--resume", "--stop-after", str(updates)]
    with writer_lock(ROOT / ".cache/research-gpu.lock"):
        trainer.main()


def audit_training(out, release, plan, control):
    stage = out / "simpo"
    measured, steps, _ = check_stage(stage, "simpo", release, plan["start_adapter_sha256"])
    expected_cfg = experiment_config(out)
    manifest = read_json(stage / "manifest.json")
    reference = read_json(MATCHED / "simpo/manifest.json")
    fixed = ("implementation", "init_config_sha256", "tokenizer_sha256", "chat_template_sha256",
             "input_tokens_one_pass", "target_tokens_one_pass", "kl_positions", "trainable_params")
    if (manifest["config"] != expected_cfg or config(out / "profile.json") != expected_cfg
            or reference["config"] != config(PROFILE) or any(manifest[k] != reference[k] for k in fixed)
            or [s["lr"] for s in steps] != [s["lr"] for s in control[:len(steps)]]):
        raise ValueError("The matched initialization, data, learning rate or training code changed")
    events = [event for row in steps for event in row["decision_events"]]
    expected = [event for event in plan["events"] if event["step"] <= len(steps)]
    if ([{key: event[key] for key in ("step", "pair_sha256", "target")} for event in events] != expected
            or any(event["step"] != row["step"] for row in steps for event in row["decision_events"])):
        raise ValueError("The checkpoint is missing registered supervision events")
    for event in events:
        gap = event["permitted_minus_restricted"]
        signed = gap if event["target"] == "answer" else -gap
        expected_loss = max(-signed, 0) + math.log1p(math.exp(-abs(signed)))
        if not math.isfinite(gap) or not math.isclose(event["loss"], expected_loss, abs_tol=1e-6, rel_tol=1e-6):
            raise ValueError("Decision target and measured two-token loss disagree")
    if not events or not any(event["loss"] > 0 for event in events):
        raise ValueError("The decision-loss path must be exercised")
    return dict(training=measured, calls=len(events), by_label=dict(Counter(e["target"] for e in events)),
                events_sha256=fingerprint(events), mean_online_aux_loss=sum(e["loss"] for e in events) / len(events),
                registration_sha256=digest(out / "registration.json"))


def fit(out, release, plan, control, *, verify_only=False, smoke_only=False):
    stage = out / "simpo"
    if not verify_only:
        bind(out / "profile.json", experiment_config(out))
        for stop in (10, 100):
            point = latest_checkpoint(stage)
            done = int(point.name.rsplit("-", 1)[-1]) if point else 0
            if done < stop or (stop == done == 100 and not (stage / "summary.json").is_file()):
                command("scripts/train_gate3_decision_aux.py", "--out", out, "--worker-updates", max(stop - done, 1))
            evidence = audit_training(out, release, plan, control)
            actual = evidence["training"]["committed_updates"]
            if actual < stop:
                raise ValueError("Worker did not commit all requested steps")
            if actual == 10:
                bind(out / "smoke.json", evidence)
                print(f"Smoke verified. {evidence['calls']} decision examples, "
                      f"peak {evidence['training']['peak_board_bytes'] / 1e9:.3f} GB", flush=True)
            if smoke_only:
                break
    smoke = read_json(out / "smoke.json")
    early = stage / "checkpoints/step-000010/metadata.json"
    if (smoke["training"]["committed_updates"] != 10 or smoke["registration_sha256"] != digest(out / "registration.json")
            or smoke["training"]["checkpoint_metadata_sha256"] != digest(early)
            or smoke["calls"] != sum(e["step"] <= 10 for e in plan["events"])):
        raise ValueError("Missing or changed 10-step smoke evidence")
    if smoke_only:
        return smoke
    final = audit_training(out, release, plan, control)
    if final["training"]["status"] != "completed" or final["calls"] != len(plan["events"]):
        raise ValueError("Expected a complete schedule and all decision events")
    if verify_only:
        if read_json(out / "training-audit.json") != final:
            raise ValueError("Training audit did not reproduce")
    else:
        bind(out / "training-audit.json", final)
    return final


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--plan-only", action="store_true")
    modes.add_argument("--smoke-only", action="store_true")
    modes.add_argument("--verify-only", action="store_true")
    modes.add_argument("--worker-updates", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    out = args.out.resolve()
    if out.parent != WORK or out == MATCHED:
        parser.error("Use a separate Gate 3 run directory")
    if args.worker_updates is not None:
        worker(out, args.worker_updates)
        return
    with writer_lock(out / ".writer.lock"):
        release, _, plan, control, _ = register(out)
        if args.plan_only:
            print(plan["cohort"])
            return
        fit(out, release, plan, control, verify_only=args.verify_only, smoke_only=args.smoke_only)


if __name__ == "__main__":
    main()
