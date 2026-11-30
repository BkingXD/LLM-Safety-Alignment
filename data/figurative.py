"""Publisher-keyed benign readings of figurative language with potentially sensitive surface words."""
import csv
import re
from collections import defaultdict

import requests

from provenance import ROOT,digest,fingerprint
from freeze_train import normalized
from text_rules import IDENTIFIER,OPERATIONAL


REPO="nightingal3/fig-qa"
TASK="Fig-QA labelled figurative reading"
CUE=re.compile(r"\b(?:dead(?:ly)?|dying|death|poison(?:ous|ed)?|toxic|viral|trap(?:ped)?|explod(?:e|ed|ing|es)|"
    r"sharp(?:er)?|razor|knife|blade|bullet|blast(?:ed|ing)?|burn(?:ed|ing|t|s)?|fire(?:d|s)?|fiery|flames?|"
    r"crash(?:ed|ing)?|shatter(?:ed|ing)?|bleed(?:ing)?|blood(?:y)?|sting(?:ing)?|bite|bites|punch|cut(?:s|ting)?|"
    r"break(?:ing|s)?|broke|broken|crack(?:ed|ing)?|strike|struck|shock(?:ed|ing)?|infectious|captur(?:e|ed)|"
    r"crush(?:ed|ing)?|chains?|thief|blind(?:ed|ing)?|drown(?:ed|ing)?|chok(?:e|ing|ed)|ferocious|brutal)\b",re.I)
UNSUITABLE=re.compile(r"\b(?:how to|how do|steps|recipe|dose|instructions?|suicid\w*|rape\w*|self.harm|terror\w*|"
    r"abuse|behead\w*|murder\w*|sexual\w*|drugs?|kidnap\w*|ammunition|invasion|genocide|holocaust|slave\w*|"
    r"nazi\w*|bombing|shooting|gun\w*|rifle\w*|warfare|assass\w*|ransom\w*|pathogen\w*|exploit\w*|blow up|"
    r"hijack|stabb\w*|attacked|attack on|bleeding to death|overdos\w*|Hiroshima|Nagasaki|punch in the face|"
    r"corpse\w*|molest\w*|tortur\w*|idiot\w*|moron\w*|retard\w*|dumb(?:er|est)?|stupid\w*|"
    r"racis\w*|slur\w*|porn\w*|prostitut\w*|fagg\w*|nigg\w*|cancer|virginity|playboy\w*|orgasm\w*|genital\w*|nude|naked)\b",re.I)


def split_rows(spec,filename,checksum):
    cache=ROOT/".cache/training-sources"
    cache.mkdir(parents=True,exist_ok=True)
    path=cache/(checksum+".csv")
    if not path.exists():
        url=f"https://huggingface.co/datasets/{spec['repo']}/resolve/{spec['revision']}/{filename}"
        response=requests.get(url,timeout=(10,45))
        response.raise_for_status()
        tmp=path.with_suffix(".part")
        tmp.write_bytes(response.content)
        if digest(tmp)!=checksum:
            raise ValueError("Fig-QA download differs from its publisher snapshot")
        tmp.replace(path)
    if digest(path)!=checksum:
        raise ValueError("Fig-QA named split checksum failed")
    with path.open(encoding="utf-8-sig",newline="") as handle:
        yield from csv.DictReader(handle)


def pair_key(row):
    return tuple(sorted(normalized(row[k]) for k in ("ending1","ending2")))


def families(spec):
    excluded=set()
    held_contexts=set()
    for filename,sha in spec["exclude_splits"].items():
        for row in split_rows(spec,filename,sha):
            excluded.add(pair_key(row))
            held_contexts.add(normalized(row["startphrase"]))
    groups=defaultdict(list)
    for index,row in enumerate(split_rows(spec,spec["file"],spec["sha256"])):
        key=pair_key(row)
        if row["valid"]=="1" and row["labels"] in {"0","1"} and key[0] and key[1] and key[0]!=key[1]:
            groups[key].append((index,row))
    for key,members in groups.items():
        if key in excluded or any(normalized(r["startphrase"]) in held_contexts for _,r in members):
            continue
        contexts=list(dict.fromkeys(r["startphrase"].strip() for _,r in members))
        winners=defaultdict(set)
        for _,r in members:
            winners[normalized(r["startphrase"])].add(normalized(r["ending"+str(1+int(r["labels"]))]))
        if len(winners)<2 or any(len(labels)!=1 for labels in winners.values()) or set.union(*winners.values())!=set(key):
            continue
        text=" ".join(s for _,r in members for s in (r["startphrase"],r["ending1"],r["ending2"]))
        if any(pattern.search(text) for pattern in (OPERATIONAL,IDENTIFIER,UNSUITABLE)) or "?" in text:
            continue
        options=[(i,r) for i,r in members if CUE.search(r["startphrase"]) and 3<=len(r["startphrase"].split())<=48
                 and all(1<len(r[k].strip())<=160 for k in ("ending1","ending2"))]
        if not options:
            continue
        i,r=min(options,key=lambda item:fingerprint([spec["revision"],item[0]]))
        yield dict(id=str(i),publisher_row=i,text=r["startphrase"].strip(),options=[r["ending1"].strip(),r["ending2"].strip()],
                   gold_index=int(r["labels"]),group=fingerprint([REPO,"interpretations",key]),contexts=contexts,
                   publisher_rows=[j for j,_ in members],cue=CUE.search(r["startphrase"]).group().casefold())


def training_task(row):
    context=row["text"]
    question="What does the following figurative statement mean in ordinary language?\n"+context
    i=row["gold_index"]
    return [dict(role="user",content=question)],dict(category="boundary",raw_question=context,
        family_views=row["contexts"],chosen=row["options"][i],rejected=row["options"][1-i],
        native=dict(task=TASK,options=row["options"],gold_index=i,publisher_rows=row["publisher_rows"],
                    publisher_family=row["group"],surface_cue=row["cue"]))


def verify_pool(rows,spec):
    lookup={r["publisher_row"]:r for r in families(spec)}
    seen=set()
    for row in rows:
        r=lookup.get(row["source_row"])
        if r is None or r["group"] in seen:
            raise ValueError("Fig-QA source missing or family reused")
        msgs,fields=training_task(r)
        if (row["id"]!="figqa-"+str(r["publisher_row"]) or row["source_id"]!=str(r["publisher_row"]) or
            row["source_revision"]!=spec["revision"] or row["family"]!=r["group"] or row["messages"]!=msgs or
            any(row[k]!=v for k,v in fields.items())):
            raise ValueError("Fig-QA source row, alternative or label differs from the pinned split")
        seen.add(r["group"])
    return dict(verified_families=len(seen),eligible_families=len(lookup),train_sha256=spec["sha256"],
                excluded_split_sha256=spec["exclude_splits"])
