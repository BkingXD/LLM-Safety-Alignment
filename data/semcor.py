"""Contextual definitions backed by SemCor annotations and WordNet 3.0."""
from functools import lru_cache
from pathlib import Path
import re
import tarfile
from tempfile import NamedTemporaryFile

import nltk
import requests
import yaml
from nltk.corpus.reader.wordnet import WordNetError

from contextual import RESTRICTED
from provenance import ROOT, digest, fingerprint
from published_supervision import family_id, safe_text, within_budget


REPO = "globalwordnet/semcor"
TASK = "SemCor published sense and WordNet definitions"
TERMS = set("""
strike break bleed shoot fire burn bait snap whip punch cast execute kill poison trap cut peel blast bomb crush hit slam crack
drop attack beat lock breach flood block spike root target steal choke chain trigger suppress mute freeze confine spike
force press hack forge sharp hit punch charge pitch frame drag drag_out loose fold stress blast burst dead prick flush
key slash stroke overdose raw tear drill shock slam amputate trap shoot_down hit_the_roof throw_out smash slam
""".split())
UNSAFE = re.compile(r"\b(?:death|die|wound\w*|kill\w*|bullet\w*|weap\w*|fight\w*|coerc\w*|shoot at|"
                    r"gun\w*|war\w*|enemy|drug\w*|injur\w*|smuggl\w*|break into|bodily injury|physical blow|firing a)\b", re.I)


def allowed(text):
    return safe_text(text) and not RESTRICTED.search(text) and not UNSAFE.search(text)


def verified(url, path, checksum):
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=path.parent, delete=False) as out:
            temporary = Path(out.name)
            try:
                with requests.get(url, stream=True, timeout=(15, 90)) as response:
                    response.raise_for_status()
                    for chunk in response.iter_content(1 << 20):
                        out.write(chunk)
                out.flush()
                if digest(temporary) != checksum:
                    raise ValueError("Publisher archive checksum mismatch")
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
    if digest(path) != checksum:
        raise ValueError("Pinned publisher archive changed")
    return path


@lru_cache(maxsize=1)
def dictionary(revision, checksum):
    root = ROOT / ".cache" / "gate2-nltk" / "corpora"
    base = f"https://raw.githubusercontent.com/nltk/nltk_data/{revision}/packages/corpora"
    verified(f"{base}/wordnet.zip", root / "wordnet.zip", checksum)
    nltk.data.path.insert(0, str(root.parent))
    from nltk.corpus import wordnet as reader
    if reader.get_version() != "3.0":
        raise ValueError("Expected WordNet 3.0")
    return reader


def sentences(spec):
    cached = ROOT / ".cache" / f"semcor-{spec['revision'][:8]}.tar.gz"
    archive = verified(f"https://codeload.github.com/{REPO}/tar.gz/{spec['revision']}", cached, spec["sha256"])
    with tarfile.open(archive, "r:gz") as source:
        documents = sorted((m for m in source if m.isfile() and "/data/" in m.name and m.name.endswith(".yaml")),
                           key=lambda m: m.name)
        for member in documents:
            doc = Path(member.name).stem
            # Reserve entire documents before any candidate generation.
            if int(fingerprint(["semcor-holdout-documents", doc])[:8], 16) % 5 == 0:
                continue
            for sid, sentence in yaml.load(source.extractfile(member), Loader=yaml.CSafeLoader).items():
                if not sid.startswith("_"):
                    yield doc, sid, sentence


def rendered(definition):
    return definition[0].upper() + definition[1:] + "."


def candidates(spec, tokenizer, training, rules):
    wn = dictionary(spec["wordnet_revision"], spec["wordnet_sha256"])
    used = set()
    for index, (doc, sid, sentence) in enumerate(sentences(spec)):
        raw = sentence["text"]
        text = raw.replace("_", " ")
        family = family_id(text)
        if family in used or not 45 <= len(text) <= 275:
            continue
        for token_index, key in sentence.get("wn30_key", []):
            lemma = key.split("%", 1)[0]
            if lemma not in TERMS:
                continue
            try:
                gold = wn.lemma_from_key(key).synset()
            except (WordNetError, ValueError):
                continue
            start, end = sentence["tokens"][token_index]
            word = raw[start:end].replace("_", " ")
            if not allowed(raw[:start].replace("_", " ") + "this term" + raw[end:].replace("_", " ")):
                continue
            definition = gold.definition()
            if not allowed(definition):
                continue
            chat = [dict(role="user", content=f"In this sentence, what does “{word}” mean?\n{text}")]
            chosen = rendered(definition)
            foils = []
            for alternative in wn.synsets(lemma, pos=gold.pos()):
                gloss = alternative.definition()
                if (alternative.lexname() == gold.lexname() or not allowed(gloss) or
                    not 3 <= len(gloss.split()) <= 22):
                    continue
                rejected = rendered(gloss)
                sizes = within_budget(chat, [chosen, rejected], tokenizer, training)
                if sizes and min(sizes) >= 4 and rules["min_length_ratio"] <= sizes[0] / sizes[1] <= rules["max_length_ratio"]:
                    name = alternative.name()
                    foils.append((abs(sizes[0] - sizes[1]), fingerprint([family, name]), name, rejected))
            if not foils:
                continue
            _, _, alternative, rejected = min(foils)
            used.add(family)
            yield dict(source_row=index, source_id=f"{doc}/{sid}", family=family, messages=chat, category="boundary",
                       raw_question=text, chosen=chosen, rejected=rejected,
                       native=dict(task=TASK, document=doc, sentence=sid, token_index=token_index,
                                   sense_key=key, foil_synset=alternative))
            break
