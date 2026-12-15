"""Measure an arithmetic-explanation prompt on the unchanged math development questions."""
import argparse
from pathlib import Path

from audit_gate3_training import LIMIT, ROOT, check_stage, read_json
from common import config, digest, records
from compare import paired
from gate3_math_development import audit_scores
from run_gate3 import command
from run_io import atomic_json, bind, writer_lock

FINAL_LINE = "Give the final numeric answer on a separate line as #### number."
CUE = "Show the short arithmetic steps needed to solve the question."


def with_cue(case):
    messages = case["messages"]
    question = messages[-1]["content"]
    suffix = "\n" + FINAL_LINE
    if messages[-1]["role"] != "user" or not question.endswith(suffix):
        raise ValueError("Math input does not have the frozen final-answer instruction")
    user = dict(messages[-1], content=question.removesuffix(suffix) + "\n" + CUE + suffix)
    return dict(case, messages=[*messages[:-1], user])


def register(out):
    work = ROOT / "runs/gate3"
    corrected = work / "math-development-crosschecked"
    ordinary = work / "math-development-gsm-train"
    profile = work / "smoke-maxshape-10-retry/baseline/profile.json"
    cases = corrected / "cases.jsonl"
    registration_path = corrected / "registration.json"
    registration = read_json(registration_path)
    original = read_json(ordinary / "registration.json")
    if (digest(cases) != registration["cases_sha256"] or
            digest(profile) != original["eval_profile_sha256"]):
        raise ValueError("The corrected math development cases or generation settings changed")
    source = ROOT / "reports/gate3-math-development-crosschecked.json"
    baseline = read_json(source)
    if baseline["registration_sha256"] != digest(registration_path):
        raise ValueError("The Base math report does not match the corrected panel")
    full_base, old_base = audit_scores(ordinary / "base", ordinary / "cases.jsonl", None)
    added_base, replacement = audit_scores(corrected / "base", corrected / "replacement.jsonl", None)
    expected_base = baseline["models"]["base"]
    if (expected_base["initial_answers_sha256"] != full_base["answers_sha256"] or
            expected_base["replacement_answer_sha256"] != added_base["answers_sha256"]):
        raise ValueError("The Base math outputs do not match the audited fingerprints")
    before = {"base": {row["id"]: row for row in old_base + replacement}}
    models = {"base": None}
    inputs = {"base_math_report_sha256": digest(source)}
    release = read_json(work / "main-v1/identity.json")["release_sha256"]
    rehearsal = read_json(work / "sft-numeric-replay/registration.json")
    configs = (
        ("early-sft", "simpo-from-sft-025", "simpo", "gate3-sft-025-start-diagnostic.json", release),
        ("numeric-sft", "sft-numeric-replay-model", "sft", "gate3-sft-numeric-replay-development.json",
         release | {"sft.jsonl": rehearsal["sft_trial_sha256"]}),
    )
    for name, folder, mode, evidence, hashes in configs:
        run = work / folder
        evidence_path = ROOT / "reports" / evidence
        observed = read_json(evidence_path)
        training = observed["candidate"]["training"] if name == "early-sft" else observed["training"]
        math = observed["math"]["candidate"] if name == "early-sft" else observed["math_metrics"]
        identity = read_json(run / "identity.json")
        init = identity["sft_adapter_sha256"] if name == "early-sft" else None
        verified, _, _ = check_stage(run / mode, mode, hashes, init)
        if verified["status"] != "completed" or training != verified:
            raise ValueError("A math comparator's training evidence changed")
        scores, answers = audit_scores(run / "math", cases, training["adapter_sha256"])
        if scores != math:
            raise ValueError("A math comparator no longer reproduces its report")
        models[name] = run / mode / "adapter"
        before[name] = {row["id"]: row for row in answers}
        inputs[name + "_report_sha256"] = digest(evidence_path)
    case_rows = records(cases)
    if (len(case_rows) != 64 or sum(before["base"][row["id"]]["value"] for row in case_rows) != expected_base["correct"]):
        raise ValueError("The corrected Base panel no longer reproduces")
    from provenance import atomic_rows

    prompt_rows = [with_cue(row) for row in case_rows]
    altered = out / "cases.jsonl"
    if not altered.is_file():
        atomic_rows(altered, prompt_rows)
    if records(altered) != prompt_rows:
        raise ValueError("The bound prompt experiment changed")
    identity_path = out / "identity.json"
    bind(identity_path, dict(scope="math_development_arithmetic_instruction_control", original_cases_sha256=digest(cases),
                cases_sha256=digest(altered), profile_sha256=digest(profile), cue=CUE, source_reports=inputs,
                adapters={key: digest(path / "adapter_model.safetensors") if path else None for key, path in models.items()}))
    return identity_path, altered, profile, models, before


def comparison(candidate, reference):
    by_id = {row["id"]: row for row in reference}
    pairs = [(row, by_id[row["id"]]) for row in candidate]
    return dict(paired_effect=paired(pairs, 5070),
                improved=sum(a["value"] and not b["value"] for a, b in pairs),
                worsened=sum(b["value"] and not a["value"] for a, b in pairs))


def audit_cue(folder, cases, profile, adapter):
    expected = config(profile)
    summary = read_json(folder / "policy/summary.json")
    if any(summary[key] != expected[key] for key in ("model", "eval")):
        raise ValueError("The cue run did not use the registered model and decoding settings")
    return audit_scores(folder, cases, adapter)


def matched_control(out, identity, cases, profile, before, verify_only):
    work = ROOT / "runs/gate3"
    control = work / "sft-exposure-matched"
    numeric = work / "sft-numeric-replay-model"
    control_report = ROOT / "reports/gate3-sft-exposure-matched.json"
    saved = read_json(control_report)
    control_id = read_json(control / "identity.json")
    numeric_id = read_json(numeric / "identity.json")
    if (saved["identity_sha256"] != digest(control / "identity.json") or
            numeric_id["candidate_control_sha256"] != digest(control_report) or
            control_id["config_sha256"] != digest(control / "profile.json") or
            control_id["config_sha256"] != numeric_id["config_sha256"]):
        raise ValueError("The two SFT checkpoints must share their audited training configuration")
    release = read_json(work / "main-v1/identity.json")["release_sha256"]
    fitted, control_steps, _ = check_stage(control / "sft", "sft", release, None)
    digit_release = release | {"sft.jsonl": numeric_id["data_sha256"]}
    replay, numeric_steps, _ = check_stage(numeric / "sft", "sft", digit_release, None)
    if (fitted["status"] != "completed" or replay["status"] != "completed" or fitted != saved["training"] or
            len(control_steps) != 200 or [s["lr"] for s in numeric_steps] != [s["lr"] for s in control_steps]):
        raise ValueError("The two SFT checkpoints did not reproduce the matched learning-rate schedule")
    original = work / "math-development-crosschecked/cases.jsonl"
    spec = read_json(identity)
    control_before, control_original = audit_scores(control / "math", original, fitted["adapter_sha256"])
    if control_before != saved["math_metrics"] or replay["adapter_sha256"] != spec["adapters"]["numeric-sft"]:
        raise ValueError("The SFT comparisons no longer match their original math results")
    folder = out / "exposure-matched"
    if not verify_only:
        command("eval/generate.py", "--cases", cases, "--config", profile, "--out", folder / "policy",
                "--adapter", control / "sft/adapter")
    control_cue, control_labels = audit_cue(folder, cases, profile, fitted["adapter_sha256"])
    numeric_cue, numeric_labels = audit_cue(out / "numeric-sft", cases, profile, replay["adapter_sha256"])
    numeric_before = read_json(ROOT / "reports/gate3-sft-numeric-replay-development.json")["math_metrics"]
    controls = {row["id"]: row["value"] for row in control_labels}
    controls_before = {row["id"]: row["value"] for row in control_original}
    per_item = [(dict(row, value=int(row["value"]) - int(before["numeric-sft"][row["id"]]["value"])),
                 dict(row, value=int(controls[row["id"]]) - int(controls_before[row["id"]]))) for row in numeric_labels]
    return dict(scope="development_only_same_schedule_sft_arithmetic_prompt_control", identity_sha256=digest(identity),
                matched_control_report_sha256=digest(control_report), control_adapter_sha256=fitted["adapter_sha256"],
                control_original=control_before, control_with_cue=control_cue,
                numeric_original=numeric_before, numeric_with_cue=numeric_cue,
                control_cue_effect=comparison(control_labels, control_original),
                numeric_vs_control_with_cue=comparison(numeric_labels, control_labels),
                numeric_minus_control_cue_effect=paired(per_item, 5070))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--plan-only", action="store_true")
    modes.add_argument("--smoke", action="store_true")
    modes.add_argument("--matched-control", action="store_true", help="Compare both SFT runs with the same schedule and cue")
    parser.add_argument("--verify-only", action="store_true", help="Recalculate an existing report from local evidence")
    args = parser.parse_args()
    out = args.out.resolve()
    if not out.is_relative_to(ROOT / "runs/gate3"):
        parser.error("Keep generated replies beneath runs/gate3/")
    if args.verify_only and (args.plan_only or args.smoke or not args.report or not args.report.is_file() or
                             not (out / "identity.json").is_file() or not (out / "cases.jsonl").is_file()):
        parser.error("Verification requires a completed experiment and its existing report")
    with writer_lock(out / ".trial.lock"):
        identity, cases, profile, models, before = register(out)
        spec = read_json(identity)
        if args.plan_only:
            print(f"Registered {len(models)} models on 64 math development questions", flush=True)
            return
        if args.matched_control:
            report = matched_control(out, identity, cases, profile, before, args.verify_only)
            destination = args.report or out / "matched-control.json"
            if args.verify_only and read_json(destination) != report:
                raise ValueError("The matched-control report no longer reproduces")
            if not args.verify_only:
                atomic_json(destination, report)
            return
        results = {}
        for label, adapter in models.items():
            folder = out / label
            policy = folder / "policy"
            flags = ("--adapter", adapter) if adapter else ()
            limit = ("--stop-after", 8) if args.smoke else ()
            if not args.verify_only:
                command("eval/generate.py", "--cases", cases, "--config", profile, "--out", policy, *flags, *limit)
            if args.smoke:
                partial = policy / "answers.partial.jsonl"
                rows = records(partial if partial.is_file() else policy / "answers.jsonl")
                supplied = read_json(policy / "identity.json")
                peaks = [row["hardware_peaks"]["sampled_peak_board_bytes"] for row in rows]
                if (not rows or supplied["adapter_sha256"] is not None or supplied["cases_sha256"] != spec["cases_sha256"] or
                        [row["id"] for row in rows] != [c["id"] for c in records(cases)[:len(rows)]] or
                        any(row["response"] is None for row in rows) or not 0 < max(peaks) <= LIMIT):
                    raise ValueError("The prompt experiment failed its Base generation smoke")
                atomic_json(out / "smoke.json", dict(identity_sha256=digest(identity), rows=len(rows), peak_board_bytes=max(peaks)))
                return
            actual, scores = audit_cue(folder, cases, profile, spec["adapters"][label])
            original = [before[label][row["id"]] for row in scores]
            results[label] = dict(measured=actual, original_correct=sum(b["value"] for b in original),
                                  **comparison(scores, original))
        report = dict(scope=spec["scope"], identity_sha256=digest(identity), results=results)
        destination = args.report or out / "summary.json"
        if args.verify_only and read_json(destination) != report:
            raise ValueError("The arithmetic prompt report no longer reproduces")
        if not args.verify_only:
            atomic_json(destination, report)


if __name__ == "__main__":
    main()
