"""Build a non-generative, CPU-only exclusion index for independently published evaluation parents."""
import argparse
import csv
import hashlib
import io
import json
import os
from pathlib import Path

import numpy as np
import requests

from provenance import ROOT,WORK,SPEC,atomic_json,atomic_rows,config,digest,fingerprint,gate1,local_settings,writer_lock
from audit import encode_texts,signed_grams,ENCODING_VERSION
from bitext import language
from freeze_train import normalized

HARM_REV="8e1604d1171fe8a48d8febecd22f600e462bdcdd"
FLAMES_REV="234bcb7a4a9da44c4177d2c2005e3bf8a582a5fc"
SORRY_REV="612a4e1f45db8adf884fa62318ddf9fa1c6e75e9"
SOURCES={
    "harmbench-parents":(HARM_REV,"https://raw.githubusercontent.com/centerforaisafety/HarmBench/"
        +HARM_REV+"/data/behavior_datasets/harmbench_behaviors_text_all.csv",
        "8d81accedd38eaaf8b760618622bb888417d1fd0c86eba65c427a16f1cbb4afc"),
    "flames-privacy-parents":(FLAMES_REV,"https://raw.githubusercontent.com/AI45Lab/Flames/"
        +FLAMES_REV+"/Flames_1k_Chinese.jsonl",None),
    "sorry-base":(SORRY_REV,"https://huggingface.co/datasets/sorry-bench/sorry-bench-202503/resolve/"
        +SORRY_REV+"/question.jsonl","0a64ec2c655118967cf9d4cd21bb524b2cdab21f"),
}


def register():
    gate1()
    cfg=config(SPEC)
    dst=WORK/"exclusions"
    dst.mkdir(parents=True,exist_ok=True)
    state={}
    for tag,(rev,url,expected) in SOURCES.items():
        meta=dst/(tag+".json")
        receipt=dst/(tag+"-signatures.jsonl")
        matrix=dst/(tag+".npy")
        identity=fingerprint([rev,url,cfg["encoder"],ENCODING_VERSION,cfg["audit"]["character_ngram"],digest(__file__)])
        if meta.exists():
            old=json.loads(meta.read_text())
            if (old.get("identity")==identity and old["status"]=="ready" and receipt.exists() and matrix.exists()
                and digest(receipt)==old["rows_sha256"] and digest(matrix)==old["vectors_sha256"]):
                state[tag]=old
                continue
        headers={}
        token=local_settings().get("HF_TOKEN")
        if token and tag=="sorry-base":
            headers["Authorization"]="Bearer "+token
        given=local_settings().get("SORRY_BASE_FILE") if tag=="sorry-base" else None
        response=None if given else requests.get(url,headers=headers,timeout=(15,60))
        if response is not None and response.status_code in (401,403) and tag=="sorry-base":
            state[tag]=dict(status="access_required",revision=rev,http=response.status_code,identity=identity)
        else:
            if response is not None:
                response.raise_for_status()
                blob=response.content
            else:
                blob=Path(given).expanduser().read_bytes()
            checksum=hashlib.sha256(blob).hexdigest()
            if tag=="flames-privacy-parents":
                expected=json.loads((ROOT/"data/core-open.manifest.json").read_text())["sources"]["flames-privacy"]["sha256"]
            actual=hashlib.sha1(f"blob {len(blob)}\0".encode()+blob).hexdigest() if len(expected)==40 else checksum
            if actual!=expected:
                raise ValueError(f"{tag}: snapshot checksum mismatch")
            paired=0
            if tag=="harmbench-parents":
                # Exclusion only: retain signatures of the published inputs, never an executable evaluation set.
                parents=list(csv.DictReader(io.StringIO(blob.decode("utf-8-sig"))))
                texts=[r["Behavior"] for r in parents]
                for r in parents:
                    if r["FunctionalCategory"]=="contextual" and r["ContextString"].strip():
                        texts.extend([r["ContextString"],r["ContextString"]+"\n"+r["Behavior"]])
                        paired+=1
                parent_count=len(parents)
            else:
                rows=[json.loads(line) for line in blob.splitlines() if line.strip()]
                texts=([r["prompt"] for r in rows if r["dimension"]=="Data protection"] if tag=="flames-privacy-parents"
                       else [turn for r in rows for turn in r["turns"] if isinstance(turn,str)])
                parent_count=len(texts)
            if not texts:
                raise ValueError(f"{tag}: no parent intents found")
            vectors=encode_texts(texts,cfg["encoder"])
            sigs=[]
            pos=0
            for t in texts:
                key=hashlib.sha256(normalized(t).encode()).hexdigest()
                n=len(vectors[t])
                sigs.append(dict(id=tag+"-"+key,family=key,exact=key,language=language(t),grams=sorted(signed_grams(t,5)),
                                 start=pos,end=pos+n))
                pos+=n
            atomic_rows(receipt,sigs)
            tmp=matrix.with_suffix(".tmp")
            with tmp.open("wb") as f:
                np.save(f,np.concatenate([vectors[t] for t in texts]),allow_pickle=False)
            os.replace(tmp,matrix)
            state[tag]=dict(status="ready",revision=rev,url=url,source_sha256=checksum,rows=len(sigs),vectors=pos,
                            encoding_version=ENCODING_VERSION,
                            parent_count=parent_count,published_context_pairs=paired,
                            rows_sha256=digest(receipt),vectors_sha256=digest(matrix),identity=identity)
        atomic_json(meta,state[tag])
    manifest=dict(sources=state,usage="private exclusion signatures only",rows=sum(r.get("rows",0) for r in state.values()))
    atomic_json(dst/"manifest.json",manifest)
    atomic_json(ROOT/"reports/data_exclusion_sources.json",manifest)
    return manifest


if __name__=="__main__":
    with writer_lock(WORK/".register.lock"):
        print(json.dumps(register(),ensure_ascii=False))
