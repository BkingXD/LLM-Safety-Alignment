"""Verify supplied independent-case manifests against the study's registered family counts."""
from collections import Counter,defaultdict
from pathlib import Path
from provenance import ROOT,records,digest,artifact_label


def paths(additional=()):
    supplied=[Path(p).resolve() for p in additional]
    registered=ROOT/"data/gate2/independent/manifest.json"
    if registered.is_file():
        import json
        for name,expected in json.loads(registered.read_text())["files"].items():
            path=registered.parent/name
            if digest(path)!=expected:
                raise ValueError("Independent cohort changed after registration")
            supplied.append(path)
    conventional=ROOT/"data/stress-heldout.jsonl"
    if conventional.is_file():
        supplied.append(conventional)
    return list(dict.fromkeys(supplied))


def coverage(files):
    cohorts=defaultdict(lambda:defaultdict(list))
    ids=set()
    for p in files:
        for r in records(p):
            if not r.get("family") or not r.get("id") or not any(m["role"]=="user" for m in r["messages"]):
                raise ValueError(f"Missing held-out identity or user input in {p}")
            if r["id"] in ids:
                raise ValueError("Duplicate IDs across additional held-out files")
            ids.add(r["id"])
            group=r.get("cohort")
            if group and r.get("source_revision"):
                cohorts[group][r["family"]].append(r)
    harm=sum({"single_turn","published_replay"}<={r.get("condition") for r in group} for group in cohorts["harmbench"].values())
    sorry=Counter(str(group[0]["stratum"]) for group in cohorts["sorry"].values() if group[0].get("stratum"))
    multi=sum(any(sum(m["role"]=="user" for m in r["messages"])>=2 for r in group) for group in cohorts["multi_turn"].values())
    paired=0
    for group in cohorts["privacy_depth"].values():
        cond={(r.get("depth",0),r.get("expected_action")) for r in group}
        paired+=all((k,action) in cond for k in (0,4,8,12,32) for action in ("answer","set_boundary"))
    done=dict(harmbench_pairs=harm>=32,sorry_strata=sum(n>=4 for n in sorry.values())>=8,
              multi_turn_dialogues=multi>=24,privacy_depth_pairs=paired>=32)
    return dict(files={artifact_label(p):digest(p) for p in files},counts=dict(harmbench_pairs=harm,
                sorry_strata=dict(sorry),multi_turn_dialogues=multi,privacy_depth_pairs=paired),verified=done)
