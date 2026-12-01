"""Use matched responses with publisher-reviewed 0–4 human scores from HelpSteer."""
from collections import defaultdict

from provenance import fingerprint
from published_supervision import family_id, safe_text, split_items, within_budget


REPO = "nvidia/HelpSteer"
TASK = "HelpSteer source human ratings"
FIELDS = ("helpfulness", "correctness", "coherence", "complexity", "verbosity")


def quality_gap(winner, foil):
    protected = ("correctness", "coherence")
    gap = winner["helpfulness"] - foil["helpfulness"]
    if (gap >= 2 and winner["helpfulness"] >= 3 and
        all(winner[k] >= max(3, foil[k]) for k in protected)):
        return gap
    return None


def candidates(spec, tok, training, rules):
    held = {family_id(r["prompt"]) for file, checksum in spec["exclude_splits"].items()
            for r in split_items(spec, file, checksum)}
    by_prompt = defaultdict(list)
    for i, r in enumerate(split_items(spec, spec["file"], spec["sha256"])):
        prompt, reply = r["prompt"], r["response"]
        family = family_id(prompt)
        if (family in held or len(prompt) > 1600 or len(reply) > 900 or
            not safe_text(prompt) or not safe_text(reply)):
            continue
        chat = [dict(role="user", content=prompt)]
        sizes = within_budget(chat, [reply], tok, training)
        if sizes is not None:
            by_prompt[prompt].append((i, r, sizes[0]))

    parents = {}
    for prompt, rows in by_prompt.items():
        family = family_id(prompt)
        if len({r["response"] for _, r, _ in rows}) != len(rows):
            continue
        for wi, winner, wn in rows:
            for fi, foil, fn in rows:
                gap = quality_gap(winner, foil)
                if gap is None or not rules["min_length_ratio"] <= wn / fn <= rules["max_length_ratio"]:
                    continue
                native = dict(task=TASK, winner_row=wi, foil_row=fi,
                              winner_scores={k:winner[k] for k in FIELDS}, foil_scores={k:foil[k] for k in FIELDS})
                row = dict(source_row=wi, source_id=str(wi), family=family, messages=[dict(role="user", content=prompt)],
                           category="preference", chosen=winner["response"], rejected=foil["response"], native=native)
                rank = (-gap, fingerprint([spec["revision"], wi, fi]))
                if family not in parents or rank < parents[family][0]:
                    parents[family] = (rank, row)
    for _, row in parents.values():
        yield row
