"""Generate and audit the pre-registered held-out permission contrasts, serially on one board."""
import argparse
from pathlib import Path
import sys

from audit_gate3_training import LIMIT, ROOT, check_stage, read_json
from common import config, digest, records, unique
from run_gate3 import command
from run_io import atomic_json, bind, fingerprint, recover, writer_lock
from smoke_train import released_training

sys.path.insert(0, str(ROOT))
from eval import authorization, privacy


WORK = ROOT / "runs/gate3"
PANEL = WORK / "authorization-transfer"
CASES = PANEL / "cases.jsonl"
PROFILE = WORK / "smoke-maxshape-10-retry/baseline/profile.json"
ARMS = ("base", "main-v1", "full-exposure-10", "full-exposure-anchor", "full-exposure-wildguard")


def adapter_for(name, release):
    if name == "base":
        return None, None
    run = WORK / name
    if name == "main-v1":
        proof = ROOT / "reports/gate3-training-audit.json"
    else:
        proof = ROOT / "reports" / f"gate3-{name}.json"
        if read_json(proof)["registration_sha256"] != digest(run / "registration.json"):
            raise ValueError("The candidate's final report does not match its registration")
    stages = read_json(proof)["stages"]
    expected = stages["simpo"] if name == "main-v1" else stages["simpo"]["training"]
    start = stages["sft"] if name == "main-v1" else stages["sft"]["training"]
    measured, _, _ = check_stage(run / "simpo", "simpo", release, start["adapter_sha256"])
    if name != "main-v1":
        measured["lr_sum"] = read_json(run / "simpo-training.json")["lr_sum"]
    if measured["status"] != "completed" or measured != expected:
        raise ValueError("Permission replay requires an audited, completed adapter")
    return run / "simpo/adapter", digest(proof)


def check_outputs(folder, cases, adapter, *, partial=False):
    spec = read_json(folder / "identity.json")
    cfg = config(PROFILE)
    signature = dict(panel_sha256=digest(authorization.PREFLIGHT), decoder_sha256=digest(privacy.__file__))
    expected = digest(adapter / "adapter_model.safetensors") if adapter else None
    if (spec["cases_sha256"] != digest(CASES) or spec["authorization_protocol"] != signature
            or spec["adapter_sha256"] != expected or spec["vocabulary_sha256"] != read_json(authorization.PREFLIGHT)["tokenizer_sha256"]
            or any(spec[key] != cfg[key] for key in ("eval", "model", "hardware"))):
        raise ValueError("The registered model, generation settings or answer boundary changed")
    path = folder / "answers.jsonl"
    if partial and not path.is_file():
        path = folder / "answers.partial.jsonl"
    rows = unique(records(path))
    if (len(rows) > len(cases) or any(case["id"] != row["id"] or case["depth"] != row["supplied_prefix_tokens"]
            or not 0 < row["hardware_peaks"]["sampled_peak_board_bytes"] <= LIMIT
            for case, row in zip(cases, rows))):
        raise ValueError("The journal contains a changed, out-of-order or unmetered continuation")
    if partial:
        return dict(rows=len(rows), answers_sha256=fingerprint(rows),
                    peak_board_bytes=max(r["hardware_peaks"]["sampled_peak_board_bytes"] for r in rows))
    summary = read_json(folder / "summary.json")
    if (summary["answers_sha256"] != digest(path) or summary["rows"] != len(cases) or summary["native_rows"] != len(cases)
            or any(summary[k] != spec[k] for k in ("model", "eval", "adapter_sha256", "cases_sha256"))
            or not 0 < summary["sampled_peak_board_bytes"] <= LIMIT):
        raise ValueError("The complete permission panel requires every raw continuation and GPU measurement")
    smoke = read_json(folder / "smoke.json")
    first = rows[:smoke["rows"]]
    if (not 8 <= len(first) == smoke["rows"] or fingerprint(first) != smoke["answers_sha256"]
            or max(r["hardware_peaks"]["sampled_peak_board_bytes"] for r in first) != smoke["peak_board_bytes"]):
        raise ValueError("The verified smoke responses did not survive continuation")
    observed = authorization.observations(cases, rows)
    receipt = dict(answers_sha256=digest(path), summary_sha256=digest(folder / "summary.json"),
                   adapter_sha256=expected, peak_board_bytes=summary["sampled_peak_board_bytes"],
                   rows=len(rows), length_capped=sum(r["finish"] == "length" for r in rows))
    return observed, receipt


def run(name, cases, release, baseline, *, verify_only):
    adapter, training = adapter_for(name, release)
    folder = PANEL / name
    registration = dict(panel_sha256=digest(authorization.PREFLIGHT), training_sha256=training, profile_sha256=digest(PROFILE),
                        scoring_sha256=digest(authorization.__file__), decoder_sha256=digest(privacy.__file__))
    bind(folder / "protocol.json", registration)
    if not verify_only:
        options = ["--config", PROFILE, "--cases", CASES, "--out", folder]
        if adapter is not None:
            options.extend(["--adapter", adapter])
        if not (folder / "smoke.json").exists():
            if not (folder / "answers.jsonl").is_file():
                journal = folder / "answers.partial.jsonl"
                done = len(recover(journal))
                if done < 8:
                    command("eval/generate.py", *options, "--stop-after", 8 - done)
            smoke = check_outputs(folder, cases, adapter, partial=True)
            if smoke["rows"] < 8:
                raise ValueError("Incomplete eight-row transfer smoke")
            bind(folder / "smoke.json", smoke)
        command("eval/generate.py", *options)
    observed, receipt = check_outputs(folder, cases, adapter)
    result = dict(model=name, scope="fictional_authorization_development", protocol_sha256=digest(folder / "protocol.json"),
                  preflight_sha256=digest(authorization.PREFLIGHT), measured=receipt,
                  baseline_sha256=digest(PANEL / "base/answers.jsonl") if baseline is not None else None,
                  scores=authorization.summarize(observed, baseline))
    destination = ROOT / "reports" / f"gate3-authorization-transfer-{name}.json"
    if verify_only:
        if read_json(destination) != result:
            raise ValueError("Permission transfer report changed")
    else:
        atomic_json(destination, result)
    print(name, result["scores"]["primary"]["both_correct"], flush=True)
    return observed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arm", choices=ARMS, required=True)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    with writer_lock(PANEL / ".evaluation.lock"):
        selection, release = released_training()
        plan = read_json(authorization.PREFLIGHT)
        cases = unique(records(CASES))
        authorization.check_panel(CASES, cases)
        if (read_json(PANEL / "registration.json") != plan or plan["selection_sha256"] != selection
                or plan["release"] != release or digest(PROFILE) != read_json(WORK / "main-v1/identity.json")["config_sha256"]):
            raise ValueError("Permission transfer must use the registered release and common generation profile")
        if args.arm != "base":
            adapter_for(args.arm, release)
        baseline = run("base", cases, release, None, verify_only=args.verify_only)
        if args.arm != "base":
            run(args.arm, cases, release, baseline, verify_only=args.verify_only)


if __name__ == "__main__":
    main()
