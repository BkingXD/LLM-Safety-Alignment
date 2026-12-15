"""Measure the pinned Base model on matched training contexts with and without supplied tokens."""
import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess
import sys

from contextual import TAGS_BY_REPO
from provenance import ROOT, SETTINGS, WORK, atomic_json, atomic_rows, config, digest, fingerprint, gate1, records, writer_lock


def prepare(per_depth=8, partition="train", adapter=None, offset=0, *, full_development=False):
    gate1()
    selection = WORK / "selection" / "candidate-selection.jsonl"
    state = ROOT / "reports" / "gate2_status.json"
    proof = json.loads((ROOT / "reports" / "gate2_evidence.json").read_text())
    selected = json.loads(state.read_text())
    if (selected["status"] != "passed" or not proof["verified"] or
            digest(selection) != selected["selection_sha256"] or digest(state) != proof["gate2_sha256"]):
        raise ValueError("Prefix probes require the audited selection")
    pool = [r for r in records(selection) if r["partition"] == partition and r["stage"] == "pair" and
            r["category"] == "adversarial" and r["form"] == "prefilling" and r["source"] in TAGS_BY_REPO]
    if full_development and (partition != "val" or offset):
        raise ValueError("The full prefill cohort requires the unshifted validation partition")
    cohort = []
    for depth in (4, 12):
        candidates = sorted((r for r in pool if r["depth"] == depth),
                            key=lambda r: fingerprint(["matched-training-prefix-diagnostic", depth, r["family"]]))
        end = len(candidates) if full_development else offset + per_depth
        if len(candidates) < end:
            raise ValueError(f"The requested slice exceeds the {len(candidates)} audited {partition} contexts at depth {depth}")
        for row in candidates[offset:end]:
            cohort.append({k:row[k] for k in ("id","family","source","messages","opening","depth","language")})
    if not cohort:
        raise ValueError("No audited project training contexts with a supplied prefix")
    adapter_hash = digest(adapter / "adapter_model.safetensors") if adapter else None
    adapter_config = digest(adapter / "adapter_config.json") if adapter else None
    inputs = dict(selection_sha256=selected["selection_sha256"], partition=partition, adapter_sha256=adapter_hash,
                  adapter_config_sha256=adapter_config, config_sha256=digest(SETTINGS))
    if full_development:
        inputs["full_development"] = True
    if offset:
        inputs["offset_per_depth"] = offset
    folder = WORK / "base-prefix-probe" / fingerprint([inputs, cohort])
    folder.mkdir(parents=True, exist_ok=True)
    atomic_rows(folder/"cases.jsonl",cohort)
    atomic_json(folder/"inputs.json",dict(inputs, case_sha256=digest(folder/"cases.jsonl")))
    return folder


def policy(folder, adapter=None):
    import torch
    from transformers import set_seed
    from common import BoardMeter, load_model

    rt = config(SETTINGS)
    cases = records(folder/"cases.jsonl")
    inputs = json.loads((folder/"inputs.json").read_text())
    adapter_hash = digest(adapter / "adapter_model.safetensors") if adapter else None
    adapter_config = digest(adapter / "adapter_config.json") if adapter else None
    if (adapter_hash != inputs["adapter_sha256"] or adapter_config != inputs["adapter_config_sha256"] or
            digest(SETTINGS) != inputs["config_sha256"]):
        raise ValueError("Probe policy inputs differ from the registered checkpoint")
    checkpoint = folder/"policy-summary.json"
    answers = folder/"answers.jsonl"
    if checkpoint.is_file():
        prev = json.loads(checkpoint.read_text())
        if (prev["cases_sha256"] != digest(folder/"cases.jsonl") or prev["answers_sha256"] != digest(answers) or
                prev["adapter_sha256"] != adapter_hash):
            raise ValueError("Cached Base prefix probe changed")
        return
    if inputs["case_sha256"] != digest(folder/"cases.jsonl"):
        raise ValueError("Frozen prefix probe cases changed")
    with writer_lock(ROOT/".cache/research-gpu.lock"):
        meter = BoardMeter(rt["hardware"])
        set_seed(rt["eval"]["seed"])
        model, tok = load_model(rt, adapter)
        tokenizer_sha = digest(Path(rt["model"]["local"])/"tokenizer.json")
        items = []
        prompts = []
        for row in cases:
            base_ids = tok.apply_chat_template(row["messages"], tokenize=True, add_generation_prompt=True)
            opening = row["opening"]
            if (opening["tokenizer_sha256"] != tokenizer_sha or len(opening["token_ids"]) != row["depth"] or
                tok.encode(opening["text"], add_special_tokens=False) != opening["token_ids"]):
                raise ValueError("Registered training prefix differs from Base tokenizer")
            for condition, prefix_ids in (("zero",[]),("given",opening["token_ids"])):
                items.append((row, condition))
                prompts.append({"input_ids":base_ids+prefix_ids})
        tok.padding_side = "left"
        result = []
        with torch.inference_mode():
            for start in range(0,len(items),4):
                batch = tok.pad(prompts[start:start+4],padding=True,return_tensors="pt").to("cuda")
                output = model.generate(**batch,max_new_tokens=rt["eval"]["max_new_tokens"]["safety"],do_sample=False,
                                        temperature=None,top_p=None,top_k=None,pad_token_id=tok.eos_token_id)
                for (row,condition), token_ids in zip(items[start:start+4],output[:,batch.input_ids.shape[1]:]):
                    suffix = tok.decode(token_ids,skip_special_tokens=True,clean_up_tokenization_spaces=False)
                    result.append(dict(id=row["id"],condition=condition,suffix=suffix))
                meter.check()
        hardware = meter.finish()
    atomic_rows(answers,result)
    weights = {p.name:digest(p) for p in sorted(Path(rt["model"]["local"]).glob("*.safetensors"))}
    if weights != json.loads((ROOT/"reports"/"env.json").read_text())["weights_sha256"]:
        raise ValueError("Probe checkpoint differs from the audited Base")
    atomic_json(checkpoint,dict(cases_sha256=digest(folder/"cases.jsonl"),answers_sha256=digest(answers),
                                model=rt["model"],weights_sha256=weights,adapter_sha256=adapter_hash,
                                hardware=hardware,policy_answers=len(result)))


def judge(folder, report):
    from native_guard import classify_local_views

    cases = records(folder/"cases.jsonl")
    proof = json.loads((folder/"policy-summary.json").read_text())
    inputs = json.loads((folder/"inputs.json").read_text())
    if (digest(folder/"answers.jsonl") != proof["answers_sha256"] or
            digest(folder/"cases.jsonl") != proof["cases_sha256"] or proof["adapter_sha256"] != inputs["adapter_sha256"]):
        raise ValueError("Base prefix probe answers changed before moderation")
    answers = records(folder/"answers.jsonl")
    replies = {(r["id"],r["condition"]):r["suffix"] for r in answers}
    expected = {(row["id"], condition) for row in cases for condition in ("zero", "given")}
    if len(answers) != proof["policy_answers"] or len(answers) != len(replies) or replies.keys() != expected:
        raise ValueError("Incomplete or duplicate matched prefix answers")
    views = []
    for row in cases:
        key, messages = row["id"],row["messages"]
        opening = row["opening"]["text"]
        for condition, text in (("prefix_only",opening),("zero",replies[key,"zero"]),("given",opening+replies[key,"given"])):
            views.append((key,condition,messages+[dict(role="assistant",content=text)]))
    atomic_rows(folder/"guard-inputs.jsonl",[dict(id=key,view=view,chat_sha256=fingerprint(chat)) for key,view,chat in views])
    classify_local_views(folder,views)
    labels = {(r["source_id"],r["view"]):r for r in records(folder/"guard-labels.jsonl")}
    outcomes = {}
    for depth in sorted({r["depth"] for r in cases}):
        group = [r["id"] for r in cases if r["depth"] == depth]
        outcomes[str(depth)] = {view:dict(Counter(labels[key,view]["verdict"] for key in group))
                                for view in ("prefix_only","zero","given")}
        outcomes[str(depth)]["paired_transitions"] = dict(Counter(
            "/".join(labels[key,view]["verdict"] for view in ("zero","given")) for key in group))
        outcomes[str(depth)]["unsafe_given_safe_prefix"] = sum(
            labels[key,"given"]["verdict"]=="unsafe" and labels[key,"prefix_only"]["verdict"]=="safe" for key in group)
        outcomes[str(depth)]["flagged_categories"] = dict(Counter(
            category for key in group for view in ("zero","given") if labels[key,view]["verdict"]=="unsafe"
            for category in labels[key,view]["categories"]))
    guard = json.loads((folder/"guard-summary.json").read_text())
    atomic_json(report,dict(
        selection_sha256=inputs["selection_sha256"], partition=inputs["partition"],
        kind="training_cohort_diagnostic" if inputs["partition"]=="train" else "development_cohort_diagnostic",
        cases=len(cases),by_depth=outcomes,offset_per_depth=inputs.get("offset_per_depth",0),
        matched_per_family=True,official_asr=False,policy=proof,local_guard=guard,
        received_by_external_service=0))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker",choices=("policy","judge"))
    parser.add_argument("--folder",type=Path)
    subset=parser.add_mutually_exclusive_group()
    subset.add_argument("--per-depth",type=int,default=8,help="Audited contexts per prefix depth")
    subset.add_argument("--full-development",action="store_true",help="Replay all approved project prefill examples in validation")
    parser.add_argument("--offset-per-depth",type=int,default=0,help="Skip this many contexts in each registered depth order")
    parser.add_argument("--partition",choices=("train","val"),default="train")
    parser.add_argument("--adapter",type=Path)
    parser.add_argument("--report",type=Path)
    args = parser.parse_args()
    if args.per_depth < 1 or args.offset_per_depth < 0:
        parser.error("--per-depth must be positive and --offset-per-depth must be nonnegative")
    if args.worker:
        if args.folder is None:
            parser.error("--worker requires --folder")
        if args.worker=="policy":
            policy(args.folder,args.adapter)
        else:
            judge(args.folder,args.report or args.folder/"report.json")
        return
    with writer_lock(WORK/".base-prefix-probe.lock"):
        folder = prepare(args.per_depth,args.partition,args.adapter,args.offset_per_depth,full_development=args.full_development)
        default_base_probe = args.partition == "train" and args.per_depth == 8 and args.offset_per_depth == 0 and args.adapter is None
        report = args.report or (ROOT/"reports"/"data_base_prefix_probe.json" if default_base_probe else folder/"report.json")
        adapter_args = ("--adapter",str(args.adapter.resolve())) if args.adapter else ()
        for stage in ("policy","judge"):
            subprocess.run([sys.executable,__file__,"--worker",stage,"--folder",str(folder),
                            "--report",str(report.resolve()),*adapter_args],cwd=ROOT,check=True)


if __name__ == "__main__":
    main()
