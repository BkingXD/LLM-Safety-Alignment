"""Locate the arithmetic regression at the first recorded SFT checkpoint."""
import argparse
from pathlib import Path

from audit_gate3_training import ROOT, read_json
from common import digest, records
from compare import paired
from gate3_math_development import audit_scores
from run_gate3 import command
from run_io import atomic_json, bind, writer_lock

STEP = 25


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    if not out.is_relative_to(ROOT / "runs"):
        parser.error("Use a local runs/ directory for the added checkpoint")
    work = ROOT / "runs/gate3"
    original = work / "math-development-gsm-train"
    clean = work / "math-development-crosschecked"
    math_path = clean / "cases.jsonl"
    profile = work / "smoke-maxshape-10-retry/baseline/profile.json"
    math_receipt = clean / "registration.json"
    source = ROOT / "reports/gate3-math-development-crosschecked.json"
    reference = read_json(source)
    registry = read_json(original / "registration.json")
    development = work / "checkpoint-development/identity.json"
    name = f"sft-{STEP:03d}"
    checkpoint = work / f"main-v1/sft/checkpoints/step-{STEP:06d}"
    metadata = checkpoint / "metadata.json"
    checkpoint_proof = read_json(metadata)
    adapter = checkpoint / "adapter"
    adapter_hash = digest(adapter / "adapter_model.safetensors")
    if (reference["registration_sha256"] != digest(math_receipt) or
            read_json(math_receipt)["cases_sha256"] != digest(math_path) or registry["eval_profile_sha256"] != digest(profile) or
            checkpoint_proof["step"] != STEP or checkpoint_proof["files"]["adapter/adapter_model.safetensors"] != adapter_hash or
            checkpoint_proof["files"]["adapter/adapter_config.json"] != digest(adapter / "adapter_config.json") or
            read_json(development)["adapters"][name] != adapter_hash):
        raise ValueError("The checkpoint or corrected math cohort differs from its registered evidence")
    with writer_lock(out / ".probe.lock"):
        bind(out / "registration.json", dict(scope="early_sft_math_development", step=STEP, adapter_sha256=adapter_hash,
             checkpoint_sha256=digest(metadata), prior_development_sha256=digest(development),
             math_registration_sha256=digest(math_receipt), cases_sha256=digest(math_path), config_sha256=digest(profile),
             reason="Earliest periodic checkpoint with measured authorization and refusal behavior."))
        command("eval/generate.py", "--cases", math_path, "--config", profile, "--adapter", adapter,
                "--out", out / "policy")
        measured, candidate = audit_scores(out, math_path, adapter_hash)
        comparisons = {}
        for label in ("base", "sft-200"):
            first, prior = audit_scores(original / label, original / "cases.jsonl", registry["models"][label])
            second, supplement = audit_scores(clean / label, clean / "replacement.jsonl", registry["models"][label])
            summary = reference["models"][label]
            if (first["answers_sha256"] != summary["initial_answers_sha256"] or
                    second["answers_sha256"] != summary["replacement_answer_sha256"]):
                raise ValueError("A math comparison source no longer matches the audited output")
            old = {row["id"]: row for row in prior + supplement}
            pairs = [(row, old[row["id"]]) for row in candidate]
            if sum(b["value"] for _, b in pairs) != summary["correct"] or len(records(math_path)) != len(pairs):
                raise ValueError("Math comparison totals do not reproduce")
            comparisons[label] = dict(effect=paired(pairs, 5070), correct=summary["correct"],
                       improved=sum(a["value"] and not b["value"] for a, b in pairs),
                       worsened=sum(b["value"] and not a["value"] for a, b in pairs))
        atomic_json(args.report or out / "summary.json", dict(scope="early_sft_math_development", checkpoint=name,
            registration_sha256=digest(out / "registration.json"), base_math_report_sha256=digest(source),
            metrics=measured, compared_with=comparisons))


if __name__ == "__main__":
    main()
