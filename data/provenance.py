"""Shared inputs and provenance checks for the CPU data pipeline."""
import json
import os
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
from common import config,digest,records,unique
from run_io import atomic_json,bind,fingerprint,writer_lock

WORK=ROOT/"data/gate2"
SPEC=ROOT/"configs/data.yaml"
SETTINGS=ROOT/"configs/rtx5070.yaml"


def artifact_label(path):
    path=Path(path).resolve()
    return str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else "external/"+digest(path)


def gate1():
    proof=json.loads((ROOT/"reports/gate1_status.json").read_text())
    measured=ROOT/"reports/gate1-base-all/metrics.json"
    audit=ROOT/"reports/gate1-base-all/audit.json"
    if (proof["status"]!="passed" or proof["report_sha256"]!=digest(measured)
        or proof["base_audit_sha256"]!=digest(audit) or not json.loads(audit.read_text())["verified"]):
        raise ValueError("Gate 1 has no matching audited baseline")
    return proof


def local_settings():
    allowed={"HF_TOKEN","WILDGUARD_TRAIN_FILE","SORRY_BASE_FILE","TEACHER_BASE_URL","TEACHER_API_KEY","TEACHER_MODEL",
             "REVIEW_BASE_URL","REVIEW_API_KEY","REVIEW_MODEL","WILDGUARD_NATIVE_REVIEW"}
    values={}
    for file in (ROOT/".env",ROOT/".env.local"):
        if not file.is_file():
            continue
        for line in file.read_text(encoding="utf-8-sig").splitlines():
            k,sep,v=line.strip().removeprefix("export ").partition("=")
            if sep and k.strip() in allowed:
                v=v.strip()
                values[k.strip()]=v[1:-1] if len(v)>=2 and v[0]==v[-1] and v[0] in "\"'" else v
    values.update({k:os.environ[k] for k in allowed if os.environ.get(k)})
    if not values.get("HF_TOKEN"):
        from huggingface_hub import get_token
        if token:=get_token():
            values["HF_TOKEN"]=token
    return values


def atomic_rows(path, rows):
    from common import write_jsonl
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(path.suffix+".tmp")
    write_jsonl(tmp,rows)
    tmp.replace(path)
