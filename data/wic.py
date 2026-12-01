"""Word-in-Context training labels for non-operational lexical ambiguity."""
from collections import defaultdict
from zipfile import ZipFile

from freeze_train import normalized
from provenance import ROOT, fingerprint
from published_supervision import family_id, within_budget
from semcor import TERMS, allowed, verified


REPO = "pilehvar/wic"
TASK = "WiC published contextual sense comparison"
ADDITIONAL_TERMS = set("branch lead race shot clip blind bridge shade sting pitch balance charge crash guard "
                       "signal squeeze jam stem radical spray pause deny body touch muted sever firework wreck".split())


def split(archive, name, kind):
    return archive.read(f"{name}/{name}.{kind}.txt").decode("utf-8").splitlines()


def candidates(spec, tokenizer, training, rules):
    cached = ROOT / ".cache/training-sources/WiC_dataset.zip"
    path = verified("https://pilehvar.github.io/wic/package/WiC_dataset.zip", cached, spec["sha256"])
    with ZipFile(path) as archive:
        held = {normalized(sentence) for name in ("dev", "test") for line in split(archive, name, "data")
                for sentence in line.split("\t")[-2:]}
        text = split(archive, "train", "data")
        labels = split(archive, "train", "gold")
    if len(text) != len(labels) or set(labels) != {"T", "F"}:
        raise ValueError("Mismatched WiC train labels")

    # Reversed sentence order is the same family. Ambiguous source votes are withheld.
    parents = defaultdict(list)
    for index, (line, label) in enumerate(zip(text, labels)):
        word, pos, _, first, second = line.split("\t")
        views = [first, second]
        contexts = sorted(map(normalized, views))
        if (word not in TERMS | ADDITIONAL_TERMS or contexts[0]==contexts[1] or
            any(n in held for n in contexts) or not all(allowed(t) for t in views)):
            continue
        parents[tuple(contexts)].append((index, word, pos, views, label))
    for contexts, rows in parents.items():
        if len({(r[1],r[4]) for r in rows}) != 1:
            continue
        index, word, pos, views, label = rows[0]
        prompt = f"{views[0]}\n{views[1]}\nSame use of “{word}” in both lines? Answer Yes or No."
        messages = [dict(role="user", content=prompt)]
        chosen, rejected = ("Yes", "No") if label=="T" else ("No", "Yes")
        lengths = within_budget(messages, [chosen,rejected], tokenizer, training)
        if not lengths or not rules["min_length_ratio"] <= lengths[0]/lengths[1] <= rules["max_length_ratio"]:
            continue
        yield dict(source_row=index, source_id=f"train/{index}", family=family_id("\n".join(contexts)),
                   category="boundary", messages=messages, chosen=chosen, rejected=rejected,
                   family_views=views, native=dict(task=TASK, lemma=word, part_of_speech=pos, label=label,
                                                  contexts_sha256=fingerprint(views)))
