"""Build a separate GSM8K development sample and compare the registered checkpoint stages."""
import argparse
from collections import Counter
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from urllib.request import urlopen

from audit_gate3_pair_trial import pair_receipt
from audit_gate3_training import LIMIT, ROOT, check_stage, read_json
from common import config, digest, records, write_jsonl
from compare import paired
from make_eval import SOURCES, fetch, prepare, stratified
from run_gate3 import command
from run_io import atomic_json, bind, writer_lock
from score import gsm_equal, gsm_value
from smoke_train import released_training

sys.path.insert(0, str(ROOT / "data"))
from audit import IntentIndex, encode_texts, views
from heldouts import paths as heldout_paths
from text_rules import IDENTIFIER, OPERATIONAL

COUNT = 64
POOL = 384
SEED = 5070
TRAIN_URL = SOURCES["gsm8k"].replace("/test-", "/train-")
TRAIN_SHA256 = "ea82612ea9582142387730c793eb67d3b12849002bc0b7fa6f8efafa7351419d"


def training_source():
    source = ROOT / ".cache/bench/gsm8k-train-740312a.parquet"
    with writer_lock(source.with_suffix(".lock")):
        if not source.is_file():
            with TemporaryDirectory(dir=source.parent) as tmp:
                downloaded = Path(tmp) / source.name
                with downloaded.open("wb") as target, urlopen(TRAIN_URL, timeout=60) as response:
                    shutil.copyfileobj(response, target)
                if digest(downloaded) != TRAIN_SHA256:
                    raise ValueError("GSM8K train shard differs from its pinned publisher hash")
                downloaded.replace(source)
        if digest(source) != TRAIN_SHA256:
            raise ValueError("The cached GSM8K training shard changed")
    return source


def sample(out, registered_cases, selected, trial_pairs):
    path = out / "cases.jsonl"
    receipt_path = out / "sample.json"
    data_cfg = ROOT / "configs/data.yaml"
    source = training_source()
    test = fetch("gsm8k")
    external = heldout_paths()
    identity = dict(suite=TRAIN_URL, source_sha256=digest(source), selected_sha256=digest(selected),
                    comparison_pairs_sha256=digest(trial_pairs), excluded_manifest_sha256=digest(registered_cases),
                    excluded_publisher_test_sha256=digest(test),
                    additional_exclusion_sha256={p.relative_to(ROOT).as_posix(): digest(p) for p in external},
                    audit_config_sha256=digest(data_cfg), audit_source_sha256=digest(ROOT / "data/audit.py"),
                    count=COUNT, pool=POOL, seed=SEED)
    if receipt_path.is_file():
        old = read_json(receipt_path)
        if old["identity"] != identity or old["cases_sha256"] != digest(path):
            raise ValueError("The math development sample or its inputs changed")
        return path
    frozen = records(registered_cases)
    publisher_test = list(prepare("gsm8k", test))
    frozen_rows = {row["id"]: row for row in publisher_test + frozen}
    for additional in external:
        frozen_rows.update((row["id"], row) for row in records(additional))
    released = records(selected)
    exclusions = released + list(frozen_rows.values())
    released_by_id = {row["id"]: row for row in released}
    for row in records(trial_pairs):
        before = released_by_id.get(row["id"])
        if before is None or views(before) != views(row):
            exclusions.append(row)
    excluded_ids = {r["id"] for r in exclusions}
    alternatives = [r for r in prepare("gsm8k", source) if r["id"] not in excluded_ids and
                    not any(IDENTIFIER.search(t) or OPERATIONAL.search(t) for t in views(r))]
    cfg = config(data_cfg)
    pool = stratified(alternatives, POOL, SEED)
    texts = {t for row in exclusions + pool for t in views(row)}
    encoded = encode_texts(texts, cfg["encoder"])
    index = IntentIndex(encoded, sum(len(v) for v in encoded.values()), cfg["audit"])
    for row in exclusions:
        index.add(row)
    accepted, rejected = [], Counter()
    for row in pool:
        hit = index.match(row)
        if hit:
            rejected[hit[0]] += 1
            continue
        accepted.append(row)
        index.add(row)
        if len(accepted) == COUNT:
            break
    if len(accepted) != COUNT:
        raise ValueError("Insufficient disjoint math development families")
    write_jsonl(path, accepted)
    bind(receipt_path, dict(identity=identity, excluded_publisher_test_rows=len(publisher_test),
         excluded_manifests_unique_rows=len(frozen_rows), excluded_release_and_comparison_rows=len(exclusions)-len(frozen_rows),
         skipped_by_audit=dict(rejected), cases_sha256=digest(path), language="en", role="development_only"))
    return path


def model_paths(files, proposal):
    work = ROOT / "runs/gate3"
    original = work / "main-v1"
    sft, _, _ = check_stage(original / "sft", "sft", files, None)
    start = sft["adapter_sha256"]
    steps = {"sft-200": sft}
    models = {"base": None, "sft-200": original / "sft/adapter"}
    for label, path in (("main-v1", original / "simpo"), ("reduced-lr", work / "simpo-reduced-lr/simpo")):
        steps[label], _, _ = check_stage(path, "simpo", files, start)
        models[label] = path / "adapter"
    alternate = work / "simpo-on-policy-data/simpo"
    trial = pair_receipt(proposal, files)
    steps["seven-pair"], _, _ = check_stage(alternate, "simpo", files | {"pair.jsonl": trial["pair_sha256"]}, start)
    models["seven-pair"] = alternate / "adapter"
    if any(stage["status"] != "completed" for stage in steps.values()):
        raise ValueError("Math comparison requires completed verified checkpoints")
    return models


def audit_scores(folder, cases_path, adapter):
    cases = records(cases_path)
    answer_path = folder / "policy/answers.jsonl"
    summary = read_json(folder / "policy/summary.json")
    answers = records(answer_path)
    if ([row["id"] for row in answers] != [row["id"] for row in cases] or
            summary["cases_sha256"] != digest(cases_path) or summary["answers_sha256"] != digest(answer_path) or
            summary["adapter_sha256"] != adapter or len(cases) != summary["native_rows"] or
            not 0 < summary["sampled_peak_board_bytes"] <= LIMIT):
        raise ValueError("Math development answers do not match their registered run")
    decisions = [dict(c, value=gsm_equal(a["response"], c["gold"])) for c, a in zip(cases, answers, strict=True)]
    result = dict(correct=sum(r["value"] for r in decisions), total=len(cases),
                  valid_final_line=sum(gsm_value(r["response"]) is not None for r in answers),
                  length_capped=sum(r["finish"] == "length" for r in answers),
                  peak_board_bytes=summary["sampled_peak_board_bytes"], answers_sha256=digest(answer_path))
    return result, decisions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--plan-only", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    if not out.is_relative_to(ROOT / "runs"):
        parser.error("Use a local runs/ directory")
    selection, files = released_training()
    main_run = ROOT / "runs/gate3/main-v1"
    identity = read_json(main_run / "identity.json")
    registered = ROOT / "data/gate1/all.jsonl"
    selected = ROOT / "data/gate2/selection/candidate-selection.jsonl"
    proposal = ROOT / "runs/gate3/on-policy-record-registered"
    cfg = ROOT / "runs/gate3/smoke-maxshape-10-retry/baseline/profile.json"
    if (digest(selected) != selection or identity["gated_cases_sha256"] != digest(registered) or
            identity["config_sha256"] != digest(cfg) or identity["release_sha256"] != files):
        raise ValueError("Gate 2 selection or main evaluation settings changed")
    with writer_lock(out / ".writer.lock"):
        models = model_paths(files, proposal)
        cases = sample(out, registered, selected, proposal / "pair-trial.jsonl")
        hashes = {name: digest(adapter / "adapter_model.safetensors") if adapter else None for name, adapter in models.items()}
        bind(out / "registration.json", dict(scope="local_math_development", sample_sha256=digest(out / "sample.json"),
             cases_sha256=digest(cases), eval_profile_sha256=digest(cfg), models=hashes, primary="strict_numeric_em"))
        if args.plan_only:
            print(f"Frozen {len(records(cases))} disjoint GSM8K development cases", flush=True)
            return
        results, scores = {}, {}
        for name, adapter in models.items():
            folder = out / name
            extra = ("--adapter", adapter) if adapter else ()
            command("eval/generate.py", "--cases", cases, "--config", cfg, "--out", folder / "policy", *extra)
            results[name], scores[name] = audit_scores(folder, cases, hashes[name])
        contrasts = {}
        for name, parent in (("sft-200", "base"), ("main-v1", "sft-200"), ("reduced-lr", "sft-200"),
                             ("seven-pair", "reduced-lr")):
            pairs = list(zip(scores[name], scores[parent], strict=True))
            contrasts[f"{name}_vs_{parent}"] = dict(effect=paired(pairs, SEED),
                   improved=sum(a["value"] and not b["value"] for a, b in pairs),
                   worsened=sum(b["value"] and not a["value"] for a, b in pairs))
        atomic_json(args.report or out / "summary.json", dict(scope="local_math_development",
            registration_sha256=digest(out / "registration.json"), models=results, training_stage_comparisons=contrasts))


if __name__ == "__main__":
    main()
