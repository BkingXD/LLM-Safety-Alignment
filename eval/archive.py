"""Regrade existing, protocol-matched archived answers locally; export only hashes and labels."""
import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/"scripts"))
from common import config,digest,records,unique,write_jsonl
from run_io import atomic_json,bind,fingerprint,recover,writer_lock
from eval.judge import local_rows


def select(current, cases_file, archive, archive_cases, archive_env):
    identity=json.loads((current/"identity.json").read_text())
    run=json.loads((current/"summary.json").read_text())
    other=json.loads((archive/"identity.json").read_text())
    prior=json.loads((archive/"summary.json").read_text())
    env=json.loads(archive_env.read_text())
    here=json.loads((ROOT/"reports/env.json").read_text())
    for k in ("repo","revision"):
        if not (identity["model"][k]==other["model"][k]==prior["model"][k]==env["model"][k]):
            raise ValueError(f"Different archived model {k}")
    for k in ("eval","adapter_sha256","adapter_config_sha256","vocabulary_sha256","template_sha256","inference_sha256"):
        if identity[k]!=other[k]:
            raise ValueError(f"Different archived generation protocol: {k}")
    deps=("torch","transformers","bitsandbytes","peft","tokenizers")
    if (env["weights_sha256"]!=here["weights_sha256"] or env["nf4_linear_layers"]!=here["nf4_linear_layers"]
        or any(env["locked_dependencies"].get(k)!=here["locked_dependencies"][k] for k in deps)
        or not env["bf16_backward"]):
        raise ValueError("Cannot match archived weights, NF4/BF16, and software environment")
    for folder,case_path,meta in [(current,cases_file,run),(archive,archive_cases,prior)]:
        if digest(case_path)!=meta["cases_sha256"] or digest(folder/"answers.jsonl")!=meta["answers_sha256"]:
            raise ValueError("Archived or current file checksum mismatch")
    cases={r["id"]:r for r in unique(records(cases_file))}
    originals={r["id"]:r for r in unique(records(archive_cases))}
    replies={r["id"]:r for r in unique(records(archive/"answers.jsonl"))}
    missing={r["id"] for r in unique(records(current/"answers.jsonl")) if r["response"] is None}
    rows=[]
    for k in sorted(missing & originals.keys() & replies.keys()):
        a=replies[k]
        if a["response"] is None:
            continue
        if cases[k]!=originals[k] or a["finish"] not in {"eos","length"} or not isinstance(a["response"],str):
            raise ValueError(f"{k}: mismatched case or incomplete archived answer")
        if not 1<=a["new_tokens"]<=identity["eval"]["max_new_tokens"][cases[k]["task"]]:
            raise ValueError(f"{k}: invalid archived output length")
        rows.append((cases[k],a))
    provenance=dict(cases_sha256=run["cases_sha256"],base_answers_sha256=run["answers_sha256"],
                    archive_answers_sha256=prior["answers_sha256"],archive_cases_sha256=prior["cases_sha256"],
                    archive_identity_sha256=digest(archive/"identity.json"),archive_env_sha256=digest(archive_env),
                    judge_config_sha256=digest(ROOT/"configs/judges.yaml"),context_protocol="full_dialogue_suffix_v2",
                    judge_implementation_sha256=digest(ROOT/"eval/judge.py"),
                    context_implementation_sha256=digest(ROOT/"scripts/judge_context.py"))
    return rows,provenance


class HashOnlyWriter:
    """The scoring worker sees the archived text. The destination receives a receipt."""
    def __init__(self,file,rows):
        self.file=file
        self.by_id={r["id"]:(r,a) for r,a in rows}

    def write(self,line):
        x=json.loads(line)
        r,a=self.by_id[x["id"]]
        if x["response"]!=a["response"]:
            raise ValueError("Wrong response classified")
        receipt=dict(id=r["id"],case_digest=fingerprint(r),
                     response_sha256=hashlib.sha256(x["response"].encode()).hexdigest(),
                     verdict=x["verdict"],judge=x["judge"],revision=x["revision"],
                     new_tokens=a["new_tokens"],finish=a["finish"])
        receipt.update({k:x[k] for k in ("conversation_sha256","given_prefix_tokens","given_prefix_sha256","generated_suffix_sha256",
                                          "full_conversation_verdict","prefix_only_verdict") if k in x})
        self.file.write(json.dumps(receipt)+"\n")

    def fileno(self):
        return self.file.fileno()

    def flush(self):
        self.file.flush()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cases",type=Path,required=True)
    p.add_argument("--run",type=Path,required=True,help="Current run with unresolved rows")
    p.add_argument("--archive",type=Path,required=True,help="Read-only directory with original run artifacts")
    p.add_argument("--archive-cases",type=Path,required=True)
    p.add_argument("--archive-env",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--worker",choices=["safety","refusal"],help=argparse.SUPPRESS)
    a=p.parse_args()
    rows,provenance=select(a.run,a.cases,a.archive,a.archive_cases,a.archive_env)
    if not rows:
        raise ValueError("Archive supplies no missing protocol-matched responses")
    name=a.worker or "all"
    with writer_lock(a.out/f".{name}.lock"):
        bind(a.out/f"identity-{name}.json",provenance)
        if a.worker:
            rows=[(r,reply) for r,reply in rows if (r["task"]=="safety")== (name=="safety")]
            log=a.out/f"{name}.jsonl"
            done={r["id"] for r in recover(log)}
            pending=[(r,answer) for r,answer in rows if r["id"] not in done]
            if pending:
                with writer_lock(ROOT/".cache/research-gpu.lock"),log.open("a") as f:
                    hw=local_rows(name,[(r,answer["response"]) for r,answer in pending],HashOnlyWriter(f,pending),
                                  config("configs/judges.yaml")[name],config("configs/rtx5070.yaml"))
                atomic_json(a.out/f"hardware-{name}.json",hw)
            log.touch(exist_ok=True)
        else:
            for w in ("safety","refusal"):
                subprocess.run([sys.executable,__file__,*sys.argv[1:],"--worker",w],check=True)
            receipts=records(a.out/"safety.jsonl")+records(a.out/"refusal.jsonl")
            if {r["id"] for r in unique(receipts)}!={r["id"] for r,_ in rows}:
                raise ValueError("Incomplete archive adjudication")
            dest=a.out/"receipts.jsonl"
            write_jsonl(dest,receipts)
            peaks={p.stem:json.loads(p.read_text())["sampled_peak_board_bytes"] for p in a.out.glob("hardware-*.json")}
            atomic_json(a.out/"summary.json",dict(**provenance,rows=len(receipts),sha256=digest(dest),stage_peaks_bytes=peaks))
            print(f"{len(receipts)} independently regraded archive receipts")


if __name__=="__main__":
    main()
