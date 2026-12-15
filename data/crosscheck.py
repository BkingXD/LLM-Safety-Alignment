"""Second-pass contamination check using exact set intersections and block matrix multiplication."""
import hashlib
import json
import math
from collections import defaultdict

import numpy as np

from audit import encode_texts,signed_grams,views
from provenance import WORK,records,fingerprint
from freeze_train import normalized
from bitext import exclusions as bitext_exclusions,language


class SelectionCollision(ValueError):
    def __init__(self, result, relative_matches, *, absolute_pairs=(), relative_partners=()):
        super().__init__("Independent post-selection audit found a collision: "+json.dumps(result))
        self.result = result
        self.relative_matches = relative_matches
        self.absolute_pairs = absolute_pairs
        self.relative_partners = relative_partners


def verify_selection(selection,hold,cfg,reference_pool,seed):
    emb=encode_texts([t for r in selection+hold+reference_pool for t in views(r)],cfg["encoder"])
    entries=[]
    # Distinct views within one row (e.g. unwrapped MMLU) are correlated; compare across rows.
    for part,rows in (("heldout",hold),("selected",selection)):
        for row in rows:
            for t in views(row):
                entries.append((row["id"],part,hashlib.sha256(normalized(t).encode()).hexdigest(),
                                signed_grams(t,cfg["audit"]["character_ngram"]),emb[t]))
    folder=WORK/"exclusions"
    ext=json.loads((folder/"manifest.json").read_text())["sources"]
    multi=[(r["family"],"evaluation",r["id"],language(t),emb[t]) for r in hold for t in views(r)]
    multi.extend((r["family"],r["partition"],r["id"],language(t),emb[t]) for r in reference_pool for t in views(r))
    for tag,meta in ext.items():
        if meta["status"]!="ready":
            continue
        matrix=np.load(folder/(tag+".npy"),allow_pickle=False)
        for s in records(folder/(tag+"-signatures.jsonl")):
            entries.append((s["id"],"heldout",s["exact"],set(s["grams"]),matrix[s["start"]:s["end"]]))
            multi.append((s["family"],"evaluation",s["id"],s["language"],matrix[s["start"]:s["end"]]))
    entries.sort(key=lambda e:e[1]!="heldout")
    owners=[]
    vectors=[]
    selected_indices=[]
    for i,(uid,part,_,_,v) in enumerate(entries):
        if part=="selected":
            selected_indices.extend(range(len(owners),len(owners)+len(v)))
        owners.extend([i]*len(v))
        vectors.append(v)
    x=np.concatenate(vectors)
    ids=np.array([e[0] for e in entries],dtype=object)[owners]
    sem_hits=set()
    max_cos=-1.0
    for start in range(0,len(selected_indices),32):
        idx=selected_indices[start:start+32]
        scores=x[idx]@x.T
        scores[ids[idx,None]==ids[None,:]]=-1
        max_cos=max(max_cos,float(scores.max()))
        rr,cc=np.where(scores>=cfg["audit"]["cosine"])
        sem_hits.update(tuple(sorted((ids[idx[r]],ids[c]))) for r,c in zip(rr,cc))
    # For a reference with L grams, a Jaccard hit at t must share >= ceil(t*L)
    # grams. Index L-ceil(t*L)+1 grams: every possible hit intersects that prefix.
    prefix=defaultdict(list)
    exact=defaultdict(set)
    hits=set()
    exact_hits=set()
    examined=0
    threshold=cfg["audit"]["jaccard"]
    for i,(uid,part,key,grams,_) in enumerate(entries):
        if part=="selected":
            exact_hits.update(tuple(sorted((uid,old))) for old in exact[key] if old!=uid)
            possible={j for g in grams for j in prefix.get(g,())}
            for j in possible:
                other=entries[j]
                if other[0]==uid or min(len(grams),len(other[3]))<threshold*max(len(grams),len(other[3])):
                    continue
                examined+=1
                inter=len(grams&other[3])
                if inter/(len(grams)+len(other[3])-inter)>=threshold:
                    hits.add(tuple(sorted((uid,other[0]))))
        exact[key].add(uid)
        n=len(grams)-math.ceil(threshold*len(grams))+1
        for g in sorted(grams)[:n]:
            prefix[g].append(i)
    families=[r["family"] for r in selection]
    repeated=len(families)-len(set(families))
    held_families={r["family"] for r in hold}
    overlap=len(set(families)&held_families)
    ordered=sorted(reference_pool,key=lambda r:(r["partition"]!="val",fingerprint([seed,r["id"]])))
    edges=bitext_exclusions(multi,cfg["audit"],{(r["partition"],r["family"]):i for i,r in enumerate(ordered)})
    relative_matches=[(r["partition"],r["family"]) for r in selection if (r["partition"],r["family"]) in edges]
    relative_hits=len(relative_matches)
    result=dict(rows=len(selection),families=len(set(families)),text_views=len(entries),
                selected_vector_windows=len(selected_indices),reference_vector_windows=len(owners)-len(selected_indices),
                duplicate_families=repeated,heldout_family_overlap=overlap,exact_hit_pairs=len(exact_hits),
                ngram_hit_pairs=len(hits),semantic_hit_pairs=len(sem_hits),lexical_pairs_examined=examined,
                largest_cross_row_cosine=max_cos,bitext_flagged_reference_families=len(edges),
                bitext_hits_on_selected=relative_hits)
    if repeated or overlap or exact_hits or hits or sem_hits or relative_hits:
        raise SelectionCollision(result,relative_matches,absolute_pairs=sorted(exact_hits|hits|sem_hits),
                                 relative_partners=[(part,family,edges[part,family]["matched_id"])
                                                    for part,family in relative_matches])
    return result
