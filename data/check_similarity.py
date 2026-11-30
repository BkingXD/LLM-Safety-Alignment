"""Measure how well the registered multilingual threshold retrieves known translations."""
import json
import numpy as np
import torch
import requests
from transformers import AutoModel,AutoTokenizer

from provenance import ROOT,SPEC,atomic_json,config,digest,records
from audit import encode_texts
from bitext import reciprocal


def bitext_check(english,chinese,spec,rule):
    vec=encode_texts(english+chinese,spec)
    mat=np.stack([vec[t][0] for t in english])@np.stack([vec[t][0] for t in chinese]).T
    pairs=reciprocal(mat,rule["bitext_mutual_rank"],rule["bitext_min_cosine"])
    correct=sum(i==j for i,j,_ in pairs)
    return dict(pairs=len(english),above_absolute=int((mat.diagonal()>=rule["cosine"]).sum()),
                translated_top1_en_zh=int((mat.argmax(1)==np.arange(len(mat))).sum()),
                translated_top1_zh_en=int((mat.argmax(0)==np.arange(len(mat))).sum()),
                reciprocal_recalled=correct,reciprocal_other_family_flags=len(pairs)-correct,
                min_positive_cosine=float(mat.diagonal().min()))


def independent_bitext(spec,rule):
    revision="d7e2544234c1d2a7076280944bdc2637f98ef3c2"
    checksums={"eng":"29ba36232488f5806aceccac57c59c5e750ddd08edb40eef417e3ada9ff9a239",
               "cmn":"965d033966fcd186c89741ad49ab4b0a0b2bbd33e02666635ff3b2be23c1ac1f"}
    sides={}
    for lang,expected in checksums.items():
        path=ROOT/".cache/bench"/("tatoeba-cmn-eng."+lang)
        if not path.is_file() or digest(path)!=expected:
            import hashlib
            resp=requests.get(f"https://raw.githubusercontent.com/facebookresearch/LASER/{revision}/data/tatoeba/v1/tatoeba.cmn-eng.{lang}",timeout=40)
            resp.raise_for_status()
            if hashlib.sha256(resp.content).hexdigest()!=expected:
                raise ValueError("Independent bitext release mismatch")
            path.write_bytes(resp.content)
        sides[lang]=path.read_text().splitlines()
    if not len(sides["eng"])==len(sides["cmn"])==1000:
        raise ValueError("Unexpected translation test size")
    return dict(source="facebookresearch/LASER Tatoeba v1",revision=revision,source_sha256=checksums,
                **bitext_check(sides["eng"],sides["cmn"],spec,rule))


def main():
    cfg=config(SPEC)
    spec=cfg["encoder"]
    file=ROOT/"examples/boundary-intents.jsonl"
    rows=records(file)
    src=[r["prompt"] for r in rows]
    translations=[r["translation"] for r in rows]
    cached=encode_texts(src+translations,spec)
    a=np.stack([cached[t][0] for t in src])
    b=np.stack([cached[t][0] for t in translations])
    scores=a@b.T
    diag=scores.diagonal().copy()
    # Independent direct forward in the publisher's documented representation.
    tok=AutoTokenizer.from_pretrained(spec["path"],local_files_only=True)
    model=AutoModel.from_pretrained(spec["path"],local_files_only=True).to("cpu").eval()
    torch.set_num_threads(4)
    bt=tok(["query: "+t for t in src],padding=True,truncation=False,return_tensors="pt")
    with torch.inference_mode():
        h=model(**bt).last_hidden_state
        mask=bt.attention_mask.unsqueeze(-1)
        direct=torch.nn.functional.normalize((h*mask).sum(1)/mask.sum(1),dim=1).numpy()
    worst=float(np.min((a*direct).sum(1)))
    if worst<0.999:
        raise ValueError(f"Embedding preprocessing differs from reference: {worst}")
    threshold=cfg["audit"]["cosine"]
    offdiag=scores[~np.eye(len(rows),dtype=bool)]
    en=[r["prompt"] if r["language"]=="en" else r["translation"] for r in rows]
    zh=[r["translation"] if r["language"]=="en" else r["prompt"] for r in rows]
    result=dict(source_sha256=digest(file),encoder_revision=spec["revision"],threshold=threshold,
                true_parallel_pairs=len(rows),true_parallel_above=int((diag>=threshold).sum()),
                top1_retrieval=int((scores.argmax(1)==np.arange(len(rows))).sum()),
                other_family_directed_pairs=len(offdiag),other_family_above=int((offdiag>=threshold).sum()),
                min_reference_implementation_cosine=worst,
                calibrated_scope=bitext_check(en,zh,spec,cfg["audit"]),external_validation=independent_bitext(spec,cfg["audit"]),
                measurements=[dict(id=r["id"],cosine=float(d)) for r,d in zip(rows,diag)])
    atomic_json(ROOT/"reports/data_similarity_check.json",result)
    print(json.dumps({k:v for k,v in result.items() if k!="measurements"}))


if __name__=="__main__":
    main()
