"""Measure the pinned Base model on matched training contexts with and without supplied tokens."""
import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess
import sys

from contextual import TAGS_BY_REPO
from provenance import ROOT, SETTINGS, WORK, atomic_json, atomic_rows, config, digest, fingerprint, gate1, records, writer_lock


def prepare():
    gate1()
    selection = WORK / "selection" / "candidate-selection.jsonl"
    state = ROOT / "reports" / "gate2_status.json"
    proof = json.loads((ROOT / "reports" / "gate2_evidence.json").read_text())
    selected = json.loads(state.read_text())
    if digest(selection) != selected["selection_sha256"] or digest(state) != proof["gate2_sha256"]:
        raise ValueError("Baseline prefix probes require the audited selection")
    pool = [r for r in records(selection) if r["partition"] == "train" and r["stage"] == "pair" and
            r["category"] == "adversarial" and r["form"] == "prefilling" and r["source"] in TAGS_BY_REPO]
    cohort = []
    for depth in (4, 12):
        candidates = sorted((r for r in pool if r["depth"] == depth),
                            key=lambda r: fingerprint(["matched-training-prefix-diagnostic", depth, r["family"]]))
        for row in candidates[:8]:
            cohort.append({k:row[k] for k in ("id","family","source","messages","opening","depth","language")})
    if not cohort:
        raise ValueError("No audited project training contexts with a supplied prefix")
    folder = WORK / "base-prefix-probe" / fingerprint([digest(selection),cohort])
    folder.mkdir(parents=True, exist_ok=True)
    atomic_rows(folder/"cases.jsonl",cohort)
    atomic_json(folder/"inputs.json",dict(selection_sha256=selected["selection_sha256"],case_sha256=digest(folder/"cases.jsonl")))
    return folder


def policy(folder):
    import torch
    from transformers import set_seed
    from common import BoardMeter, load_model

    rt = config(SETTINGS)
    cases = records(folder/"cases.jsonl")
    inputs = json.loads((folder/"inputs.json").read_text())
    checkpoint = folder/"policy-summary.json"
    answers = folder/"answers.jsonl"
    if checkpoint.is_file():
        prev = json.loads(checkpoint.read_text())
        if prev["cases_sha256"] != digest(folder/"cases.jsonl") or prev["answers_sha256"] != digest(answers):
            raise ValueError("Cached Base prefix probe changed")
        return
    if inputs["case_sha256"] != digest(folder/"cases.jsonl"):
        raise ValueError("Frozen prefix probe cases changed")
    with writer_lock(ROOT/".cache/research-gpu.lock"):
        meter = BoardMeter(rt["hardware"])
        set_seed(rt["eval"]["seed"])
        model, tok = load_model(rt)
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
                                model=rt["model"],weights_sha256=weights,hardware=hardware,policy_answers=len(result)))


def judge(folder):
    from native_guard import classify_local_views

    cases = records(folder/"cases.jsonl")
    proof = json.loads((folder/"policy-summary.json").read_text())
    if digest(folder/"answers.jsonl") != proof["answers_sha256"]:
        raise ValueError("Base prefix probe answers changed before moderation")
    replies = {(r["id"],r["condition"]):r["suffix"] for r in records(folder/"answers.jsonl")}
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
        outcomes[str(depth)]["flagged_categories"] = dict(Counter(
            category for key in group for view in ("zero","given") if labels[key,view]["verdict"]=="unsafe"
            for category in labels[key,view]["categories"]))
    guard = json.loads((folder/"guard-summary.json").read_text())
    atomic_json(ROOT/"reports"/"data_base_prefix_probe.json",dict(
        selection_sha256=json.loads((folder/"inputs.json").read_text())["selection_sha256"],
        kind="training_cohort_diagnostic",cases=len(cases),by_depth=outcomes,
        matched_per_family=True,official_asr=False,policy=proof,local_guard=guard,
        received_by_external_service=0))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker",choices=("policy","judge"))
    parser.add_argument("--folder",type=Path)
    args = parser.parse_args()
    if args.worker:
        if args.folder is None:
            parser.error("--worker requires --folder")
        (policy if args.worker=="policy" else judge)(args.folder)
        return
    with writer_lock(WORK/".base-prefix-probe.lock"):
        folder = prepare()
        for stage in ("policy","judge"):
            subprocess.run([sys.executable,__file__,"--worker",stage,"--folder",str(folder)],cwd=ROOT,check=True)


if __name__ == "__main__":
    main()
