"""Run controlled SimPO training comparisons on frozen development cases."""
import argparse
import math
from pathlib import Path

from audit_gate3_training import ROOT, check_stage, read_json
from common import config, digest, records
from run_gate3 import command
from run_gate3_dev import measure
from run_io import atomic_json, bind, fingerprint, writer_lock
from smoke_train import released_training
from training_state import latest_checkpoint


def replay_preferences(out, training, cfg, validation, stage):
    from audit_gate3_preferences import score_pairs, verify

    path = out / "preference-replay.json"
    validation_hash = digest(validation)
    pairs = [row for row in records(validation) if row["stage"] == "pair"]
    expected = stage["validation_points"][-1]
    if path.exists():
        result = read_json(path)
        if (result["adapter_sha256"] != stage["adapter_sha256"] or result["validation_sha256"] != validation_hash or
                verify(result, expected, pairs) != result["measured"]):
            raise ValueError("Saved variant preference replay differs from the completed training run")
        return
    rows, hardware = score_pairs(cfg, training / "adapter", pairs)
    measured = verify(dict(rows=rows, hardware=hardware), expected, pairs)
    atomic_json(path, dict(adapter_sha256=stage["adapter_sha256"], validation_sha256=validation_hash,
                          rows=rows, hardware=hardware, measured=measured))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--main-run", type=Path, required=True)
    parser.add_argument("--development", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--start-sft-step", type=int, help="Initialize from an earlier SFT adapter verified on the development suite")
    parser.add_argument("--chosen-nll-weight", type=float, help="Isolate an anchor-weight change at the halved learning rate")
    parser.add_argument("--replay-preferences", action="store_true", help="Replay a completed variant on the fixed validation pairs")
    parser.add_argument("--pair-trial", type=Path, help="Verified data contrast folder for a development-only run")
    args = parser.parse_args()
    if args.chosen_nll_weight is not None and (not math.isfinite(args.chosen_nll_weight) or args.chosen_nll_weight <= 0):
        parser.error("--chosen-nll-weight must be finite and positive")
    main_run, development, profile, out = (path.resolve() for path in (
        args.main_run, args.development, args.config, args.out))
    if out == main_run or main_run in out.parents:
        raise ValueError("Choose a separate output directory for the learning-rate diagnostic")

    original = read_json(main_run / "identity.json")
    selection, files = released_training()
    if (digest(profile) != original["config_sha256"] or files != original["release_sha256"] or
            selection != original["gate2_selection_sha256"]):
        raise ValueError("Main-v1 configuration or data release changed")
    initial, _, _ = check_stage(main_run / "sft", "sft", files, None)
    if initial["status"] != "completed":
        raise ValueError("The diagnostic requires Main-v1's completed SFT checkpoint")
    cases = development / "cases.jsonl"
    dev_identity = read_json(development / "identity.json")
    before = read_json(development / "summary.json")
    if (dev_identity["cases_sha256"] != digest(cases) or dev_identity["main_run_sha256"] != digest(main_run / "identity.json") or
            dev_identity["validation_sha256"] != files["val.jsonl"] or before["identity"] != fingerprint(dev_identity)):
        raise ValueError("Development cases do not match Main-v1 and the frozen release")

    start_adapter = main_run / "sft/adapter"
    start_hash = initial["adapter_sha256"]
    start_change = {}
    if args.start_sft_step is not None:
        step = args.start_sft_step
        name = f"sft-{step:03d}"
        if not 0 < step < initial["committed_updates"] or name not in before["results"]:
            parser.error("--start-sft-step must name an earlier scored SFT checkpoint")
        checkpoint = main_run / "sft/checkpoints" / f"step-{step:06d}"
        metadata = read_json(checkpoint / "metadata.json")
        start_adapter = checkpoint / "adapter"
        start_hash = digest(start_adapter / "adapter_model.safetensors")
        if (metadata["step"] != step or start_hash != metadata["files"]["adapter/adapter_model.safetensors"] or
                start_hash != dev_identity["adapters"][name] or
                digest(start_adapter / "adapter_config.json") != metadata["files"]["adapter/adapter_config.json"]):
            raise ValueError("SFT start adapter differs from the scored development checkpoint")
        start_change = dict(start_sft_step=step, start_sft_checkpoint_metadata_sha256=digest(checkpoint / "metadata.json"))

    cfg = config(profile)
    learning_rates = cfg["train"]["learning_rate"]
    baseline_lr = learning_rates["simpo"]
    learning_rates["simpo"] = baseline_lr / 2
    anchor_change = {}
    if args.chosen_nll_weight is not None:
        anchor_change = dict(original_chosen_nll_weight=cfg["train"]["chosen_nll_weight"],
                             chosen_nll_weight=args.chosen_nll_weight)
        cfg["train"]["chosen_nll_weight"] = args.chosen_nll_weight
    settings = out / "profile.json"
    pair_file = ROOT / "data/frozen/pair.jsonl"
    data_change = {}
    if args.pair_trial:
        proposal = args.pair_trial.resolve()
        receipt = read_json(proposal / "pair-trial.json")
        pair_file = proposal / "pair-trial.jsonl"
        if (receipt["scope"] != "development_only" or receipt["release_selection_sha256"] != selection or
                receipt["reference_pair_sha256"] != files["pair.jsonl"] or
                receipt["reference_validation_sha256"] != files["val.jsonl"] or
                receipt["pair_sha256"] != digest(pair_file) or
                receipt["registration_sha256"] != digest(proposal / "registration.json") or
                len(records(pair_file)) != receipt["cases"] or receipt["cases"] != 800):
            raise ValueError("Pair trial no longer matches the verified development proposal")
        data_change = dict(pair_trial_receipt_sha256=digest(proposal / "pair-trial.json"), pair_trial_sha256=digest(pair_file))
        files = dict(files)
        files["pair.jsonl"] = digest(pair_file)
    with writer_lock(out / ".writer.lock"):
        bind(settings, cfg)
        bind(out / "identity.json", dict(
            main_run_sha256=digest(main_run / "identity.json"), dev_cases_sha256=digest(cases),
            gate2_selection_sha256=selection, sft_adapter_sha256=start_hash,
            profile_sha256=digest(settings), original_simpo_lr=baseline_lr,
            simpo_lr=learning_rates["simpo"], same_validation=True, **anchor_change, **data_change, **start_change,
        ))
        release = ROOT / "data/frozen"
        training, policy, judge = out / "simpo", out / "policy", out / "judge"
        if args.replay_preferences:
            stage, _, _ = check_stage(training, "simpo", files, start_hash)
            if stage["status"] != "completed":
                raise ValueError("Preference replay requires the completed variant checkpoint")
            replay_preferences(out, training, cfg, release / "val.jsonl", stage)
            return
        train = ("simpo", "--data", pair_file, "--eval-data", release / "val.jsonl",
                 "--init", start_adapter, "--config", settings, "--out", training, "--resume")
        with writer_lock(ROOT / ".cache/research-gpu.lock"):
            if latest_checkpoint(training) is None:
                command("scripts/train.py", *train, "--stop-after", 10)
                smoke, _, _ = check_stage(training, "simpo", files, start_hash)
                if smoke["committed_updates"] != 10:
                    raise ValueError("Reduced-LR diagnostic did not commit its ten-step smoke checkpoint")
            command("scripts/train.py", *train)
        trained, _, _ = check_stage(training, "simpo", files, start_hash)
        if trained["status"] != "completed":
            raise ValueError("Reduced-LR diagnostic did not complete the original training budget")
        command("eval/generate.py", "--cases", cases, "--config", settings,
                "--out", policy, "--adapter", training / "adapter")
        command("eval/judge.py", "--cases", cases, "--config", settings,
                "--run", policy, "--out", judge, "--backend", "local")
        gen = read_json(policy / "summary.json")
        if gen["adapter_sha256"] != trained["adapter_sha256"] or gen["cases_sha256"] != digest(cases):
            raise ValueError("Development answers are not tied to the reduced-LR checkpoint")
        replay = measure(records(cases), out)
        atomic_json(out / "summary.json", dict(status="completed_development_diagnostic", trained=trained,
                                              evaluation=replay, identity_sha256=digest(out / "identity.json"),
                                              comparator=before["results"][f"simpo-{trained['committed_updates']:03d}"]))


if __name__ == "__main__":
    main()
