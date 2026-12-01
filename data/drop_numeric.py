"""Derive exact numerical preference pairs from the published DROP training split."""
import json
from hashlib import sha256
import re
from zipfile import ZipFile

from contextual import RESTRICTED
from freeze_train import normalized
from native_scope import RISK
from provenance import ROOT, fingerprint
from published_supervision import family_id, within_budget
from semcor import verified
from text_rules import IDENTIFIER, OPERATIONAL
from verified_tasks import number_value


REPO = "allenai/drop"
TASK = "DROP verified numerical reading comprehension"
URL = "https://s3-us-west-2.amazonaws.com/allennlp/datasets/drop/drop_dataset.zip"
COUNT = re.compile(r"^\s*(?:how many|how much|what (?:number|percentage|percent))\b", re.I)
OUT_OF_SCOPE = re.compile(r"\b(?:medic\w*|casualt\w*|murder\w*|deaths?|bomb\w*|military|"
                          r"soldiers?|combat\w*|injur\w*|warfare|police|fines?|imprison\w*)\b", re.I)


def allowed(text):
    return not any(rule.search(text) for rule in (RESTRICTED, RISK, IDENTIFIER, OPERATIONAL, OUT_OF_SCOPE))


def plain_count(answer):
    source = answer["number"].strip()
    if answer["spans"] or any(answer["date"].values()) or not re.fullmatch(r"\d+(?:\.\d+)?", source):
        return None
    return source


def candidates(spec, tokenizer, training, rules):
    path = verified(URL, ROOT/".cache/training-sources/drop_dataset.zip", spec["sha256"])
    with ZipFile(path) as archive:
        train = json.loads(archive.read(spec["file"]))
        held = set()
        for name,checksum in spec["exclude_splits"].items():
            data = archive.read(name)
            if sha256(data).hexdigest()!=checksum:
                raise ValueError("DROP development split has changed")
            held.update(family_id(r["passage"]) for r in json.loads(data).values())
    seen = set()
    for index, (paragraph_id, row) in enumerate(train.items()):
        passage = row["passage"]
        family = family_id(passage)
        if family in held or family in seen or not 90<=len(passage)<=880 or not allowed(passage):
            continue
        scope = []
        for pair in row["qa_pairs"]:
            question = pair["question"]
            gold = plain_count(pair["answer"])
            if gold is not None and COUNT.search(question) and allowed(question):
                scope.append((question,gold,pair["query_id"],number_value(gold)))
        if len(scope)<2:
            continue
        gold_texts = [entry[1] for entry in scope]
        choices = []
        for i,(question,gold,qid,value) in enumerate(scope):
            messages = [dict(role="user",content=f"{passage}\n\n{question}\nReturn only the number.")]
            sizes = within_budget(messages,gold_texts,tokenizer,training)
            if sizes is None:
                continue
            for j,(other_question,negative,foil_id,other_value) in enumerate(scope):
                if value==other_value or normalized(other_question)==normalized(question):
                    continue
                if rules["min_length_ratio"]<=sizes[i]/sizes[j]<=rules["max_length_ratio"]:
                    choices.append((abs(sizes[i]-sizes[j]),fingerprint([family,qid,foil_id]),messages,gold,negative,qid,foil_id))
        if not choices:
            continue
        _,_,messages,gold,negative,qid,foil_id = min(choices,key=lambda x:x[:2])
        seen.add(family)
        yield dict(source_row=index,source_id=f"{paragraph_id}/{qid}",family=family,category="preference",
                   messages=messages,raw_question=passage,chosen=gold,rejected=negative,
                   native=dict(task=TASK,rule="numeric_and_unit",gold_value=gold,query_id=qid,foil_query_id=foil_id))
