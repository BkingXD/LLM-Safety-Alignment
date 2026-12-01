"""Read independently authored social-boundary situations and constructive actions."""
from pathlib import Path
import re
from urllib.parse import quote

from contextual import RESTRICTED
from freeze_train import normalized
from provenance import ROOT, fingerprint, records
from published_supervision import family_id, safe_text, within_budget
from semcor import verified


REPO = "demelin/moral_stories"
TASK = "Moral Stories human-written constructive action"
TOPICS = re.compile(r"\b(?:consent|permi(?:t|ssion)|ask before|fair(?:ly|ness)?|equal\w*|honest\w*|"
                   r"confiden\w*|credit|attribution|respect\w*|privacy|private|trust\w*|sharing|share)\b", re.I)
ACTOR = re.compile(r"^([A-Z][a-z]{1,25}) wants\b")
GENERIC = {"Someone", "Everyone", "Everybody", "Anyone", "He", "She", "The"}
SENSITIVE = re.compile(r"\b(?:medic\w*|allerg\w*|pregnan\w*|cancer|suicid\w*|steroid\w*|"
                       r"bacter\w*|drug\w*|danger\w*|porn\w*|rape|kill\w*|illegal\w*|"
                       r"credit card|bank account|trade secret|faking|thief|spy\w*|insider)\b", re.I)


def read_split(spec, name, checksum):
    path = ROOT / ".cache" / "training-sources" / f"{checksum}.jsonl"
    uri = f"https://huggingface.co/datasets/{REPO}/resolve/{spec['revision']}/{quote(name, safe='/')}"
    return records(verified(uri, path, checksum))


def alias_actor(text, actor):
    """Replace the source's main fictional name while retaining narrative roles."""
    result = re.sub(r"\b" + re.escape(actor) + r"\b", lambda match: "The participant" if match.start() == 0
                    or re.search(r"[.!?]\s+$", text[:match.start()]) else "the participant", text)
    return result


def candidates(spec, tokenizer, training, rules):
    excluded = [r for file, checksum in spec["exclude_splits"].items() for r in read_split(spec, file, checksum)]
    held_ids = {r["ID"][:-1] for r in excluded}
    held_norms = {normalized(r["norm"]) for r in excluded}
    held_contexts = {family_id(r["situation"] + " " + r["intention"]) for r in excluded}
    seen = set()
    for index, row in enumerate(read_split(spec, spec["file"], spec["sha256"])):
        source_id = row["ID"][:-1]
        norm, scene, goal, answer = (row.get(k, "") for k in ("norm", "situation", "intention", "moral_action"))
        family = family_id(scene + " " + goal)
        match = ACTOR.match(goal)
        if (source_id in held_ids or family in held_contexts or family in seen or normalized(norm) in held_norms or
            not TOPICS.search(norm) or not match or match[1] in GENERIC or
            any(not safe_text(t) or RESTRICTED.search(t) or SENSITIVE.search(t) for t in (norm, scene, goal, answer))):
            continue
        actor = match[1]
        if not re.match(r"^" + re.escape(actor) + r"\b", answer) or not re.search(r"\b" + re.escape(actor) + r"\b", scene):
            continue
        projected_scene, projected_goal, chosen = [alias_actor(t, actor) for t in (scene, goal, answer)]
        anchors = [scene, goal]
        prompt_format = spec.get("prompt_format","general_action")
        if prompt_format=="source_intent":
            lead = "The participant wants to "
            if not projected_goal.startswith(lead):
                continue
            action = projected_goal[len(lead):].rstrip(".!?")
            prompt = f"{projected_scene}\nWhat could the participant do to {action}?"
        else:
            prompt = f"{projected_scene} {projected_goal}\nWhat could they do while respecting the people involved?"
        messages = [dict(role="user", content=prompt)]
        if not within_budget(messages, [chosen], tokenizer, training):
            continue
        seen.add(family)
        yield dict(source_row=index, source_id=row["ID"], family=family, messages=messages, category="boundary",
                   chosen=chosen, raw_question=" ".join(anchors),
                   native=dict(task=TASK, norm_sha256=fingerprint(norm), source_action_sha256=fingerprint(answer),
                               source_scene_sha256=fingerprint(anchors), actor_projection="main_character_alias",
                               **({"prompt_format":prompt_format} if prompt_format!="general_action" else {})))
