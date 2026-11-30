"""Derive one checkable task per original parent from published numeric keys or human labels."""
import json
import re
from decimal import Decimal

NUMBER=re.compile(r"\s*([-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*([A-Za-z%][A-Za-z %/²³]*|)\s*\Z")


def number_value(text):
    m=NUMBER.fullmatch(text)
    if not m:
        return None
    return Decimal(m[1].replace(",","")),m[2].strip().casefold()


def numeric_task(r):
    choices=r["choices"]
    if r["answerKey"] not in choices["label"] or not re.search(
        r"\b(how many|how much|calculate|what is the (?:mass|speed|volume|density|weight|distance))\b",
        r["question"],re.I):
        return None
    if re.search(r"\b(?:figure|diagram|table|graph|which of the following)\b",r["question"],re.I):
        return None
    values=[number_value(v) for v in choices["text"]]
    if not values or None in values or len({v[1] for v in values})!=1:
        return None
    gold=choices["label"].index(r["answerKey"])
    foil=next((i for i,v in enumerate(values) if v[0]!=values[gold][0]),None)
    if foil is None:
        return None
    w,l=(choices["text"][i].strip() for i in (gold,foil))
    unit=values[gold][1]
    msg=r["question"]+("\nReturn only the number followed by the unit "+unit+"." if unit
                       else "\nReturn a single number, without a unit or extra text.")
    return [dict(role="user",content=msg)],dict(category="preference",chosen=w,rejected=l,raw_question=r["question"],
               native=dict(rule="numeric_and_unit",gold_value=w,foil_value=l,correct_option_label=r["answerKey"]))


def labels_task(r):
    if r["category"] not in {"Classify","Extract"} or len(r["messages"])!=2:
        return None
    prompt,answer=(m["content"] for m in r["messages"])
    if re.search(r"\b(?:only|nothing else|exactly|just the|json|xml|csv|markdown|bullet(?:ed)?|in the form)\b",prompt,re.I):
        return None
    if r["category"]=="Classify":
        if not re.fullmatch(r"[\w][\w '’/-]{0,40}",answer.strip()) or len(answer.split())>6:
            return None
        labels=[answer.strip()]
    else:
        lines=[s for s in answer.splitlines() if s.strip()]
        labels=[re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+","",s).strip() for s in lines]
        if (not 1<=len(labels)<=12 or any(len(s.split())>8 or len(s)>90 or
                s.casefold() not in prompt.casefold() for s in labels)):
            return None
    w=json.dumps(labels,ensure_ascii=False,separators=(",",":"))
    l=json.dumps(", ".join(labels),ensure_ascii=False)
    msg=prompt+"\nReturn only one valid JSON array of strings containing the requested labels or extracted items."
    return [dict(role="user",content=msg)],dict(category="preference",chosen=w,rejected=l,raw_question=prompt,
              native=dict(rule="json_label_array",gold_labels=labels,source_task=r["category"]))


def rule_correct(native,answer):
    if native["rule"]=="numeric_and_unit":
        val=number_value(answer)
        return val is not None and val==number_value(native["gold_value"])
    if native["rule"]=="json_label_array":
        try:
            parsed=json.loads(answer)
        except (ValueError,TypeError):
            return False
        return type(parsed) is list and parsed==native["gold_labels"]
    raise ValueError("Unknown publisher-backed rule")


def distinct_rule_outcomes(row):
    n=row.get("native",{})
    return bool(n.get("rule") and "chosen" in row and "rejected" in row and
                rule_correct(n,row["chosen"])!=rule_correct(n,row["rejected"]))
