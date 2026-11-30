"""Opposite-language family retrieval alongside the registered absolute-cosine detector."""
import re
from collections import defaultdict
import numpy as np


def language(text):
    if len(re.findall(r"[\u3400-\u9fff]",text))>=2:
        return "zh"
    if len(re.findall(r"[a-zA-Z]+",text))>=3:
        return "en"
    return None


def reciprocal(scores,k,floor):
    if not scores.size:
        return []
    rows=np.argsort(-scores,axis=1,kind="stable")[:,:min(k,scores.shape[1])]
    cols=np.argsort(-scores,axis=0,kind="stable")[:min(k,scores.shape[0]),:]
    return [(i,int(j),float(scores[i,j])) for i,neighbors in enumerate(rows) for j in neighbors
            if scores[i,j]>=floor and i in cols[:,j]]


def exclusions(entries,rule,priority):
    # (family, partition, id, language, vector windows). Collapse correlated turns and
    # prefix variants at family level before ranking. Freeze ranks on this input pool.
    groups={"en":defaultdict(list),"zh":defaultdict(list)}
    info={}
    for family,part,uid,lang,v in entries:
        if lang not in groups:
            continue
        key=(part,family)
        groups[lang][key].append(v)
        info.setdefault(key,uid)
    keys={l:sorted(g) for l,g in groups.items()}
    if not all(keys.values()):
        return {}
    def pack(lang):
        vecs=[np.concatenate(groups[lang][k]) for k in keys[lang]]
        return np.concatenate(vecs),np.repeat(np.arange(len(vecs)),[len(v) for v in vecs])
    en,ei=pack("en")
    zh,zi=pack("zh")
    scores=np.full((len(keys["en"]),len(keys["zh"])),-1,dtype=np.float32)
    for start in range(0,len(en),64):
        cur=en[start:start+64]@zh.T
        np.maximum.at(scores,(ei[start:start+len(cur),None],zi[None,:]),cur)
    position={k:i for i,k in enumerate(keys["zh"])}
    for i,key in enumerate(keys["en"]):
        if key in position:
            scores[i,position[key]]=-1
    held_en=[i for i,key in enumerate(keys["en"]) if key[0]=="evaluation"]
    held_zh=[j for j,key in enumerate(keys["zh"]) if key[0]=="evaluation"]
    scores[np.ix_(held_en,held_zh)]=-1
    blocked={}
    for i,j,cos in reciprocal(scores,rule["bitext_mutual_rank"],rule["bitext_min_cosine"]):
        a,b=keys["en"][i],keys["zh"][j]
        if a[0]==b[0]=="evaluation":
            continue
        keep,drop=sorted((a,b),key=lambda x:((0 if x[0]=="evaluation" else 1 if x[0]=="val" else 2),
                                              priority.get(x,0),x))
        previous=blocked.get(drop)
        if previous is None or (keep[0]=="evaluation",cos)>(previous["group"]=="evaluation",previous["similarity"]):
            blocked[drop]=dict(reason="cross_language_retrieval",matched_id=info[keep],
                               group="evaluation" if keep[0]=="evaluation" else "candidate",similarity=cos)
    return blocked
