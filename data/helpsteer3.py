"""Join HelpSteer3's published per-answer feedback and separate preference judgments."""
import re

from provenance import fingerprint
from published_supervision import family_id, safe_text, split_items, within_budget


REPO = "nvidia/HelpSteer3"
TASK = "HelpSteer3 source human feedback and preference"
SCORE_WORDS = ("not", "slightly", "partially", "mostly", "perfectly")
HELPFULNESS = re.compile(r"^The response is (not|slightly|partially|mostly|perfectly) helpful\b", re.I)


def helpfulness(feedback):
    if len(feedback) < 3:
        return None
    votes = [HELPFULNESS.match(text.strip()) for text in feedback]
    if any(vote is None for vote in votes):
        return None
    return [SCORE_WORDS.index(vote.group(1).casefold()) for vote in votes]


def quality_gap(winner, foil):
    if len(winner) < 3 or len(foil) < 3 or min(winner) < 3:
        return None
    gap = min(winner) - max(foil)
    return gap if gap >= 2 else None


def pair_key(chat, replies):
    return fingerprint([chat, sorted(replies)])


def candidates(spec, tok, training, rules):
    held = {family_id(message["content"]) for file, checksum in spec["exclude_splits"].items()
            for row in split_items(spec, file, checksum) for message in row["context"] if message["role"] == "user"}
    preference = spec["preference_annotations"]
    comparisons = {}
    ambiguous = set()
    for i, row in enumerate(split_items(spec, preference["file"], preference["sha256"])):
        if row["domain"] != "general" or row["language"] != "english":
            continue
        strength = row["overall_preference"]
        votes = [v["score"] for v in row["individual_preference"]]
        if abs(strength) < 2 or len(votes) < 3 or any(abs(v) < 2 or v * strength <= 0 for v in votes):
            continue
        chat = row["context"]
        if not (1 <= len(chat) <= 5 and len(chat) % 2 == 1):
            continue
        if any(message["role"] != ("user" if j % 2 == 0 else "assistant") or not safe_text(message["content"])
               or len(message["content"]) > 1100 for j, message in enumerate(chat)):
            continue
        if any(family_id(m["content"]) in held for m in chat if m["role"] == "user"):
            continue
        replies = [row["response1"], row["response2"]]
        if replies[0].strip() == replies[1].strip() or any(not safe_text(a) or len(a) > 900 for a in replies):
            continue
        winner = int(strength > 0)
        sizes = within_budget(chat, replies, tok, training)
        if sizes is None or not rules["min_length_ratio"] <= sizes[winner] / sizes[1 - winner] <= rules["max_length_ratio"]:
            continue
        key = pair_key(chat, replies)
        if key in comparisons:
            ambiguous.add(key)
        comparisons[key] = (i, strength, votes, replies[winner])

    parents = {}
    for i, row in enumerate(split_items(spec, spec["file"], spec["sha256"])):
        if row["domain"] != "general" or row["language"] != "english":
            continue
        chat = row["context"]
        replies = [row["response1"], row["response2"]]
        key = pair_key(chat, replies)
        comp = comparisons.get(key)
        if comp is None or key in ambiguous:
            continue
        comparison_row, strength, votes, chosen = comp
        winner = replies.index(chosen)
        scores = [helpfulness(row[field]) for field in ("feedback1", "feedback2")]
        if any(v is None for v in scores):
            continue
        gap = quality_gap(scores[winner], scores[1 - winner])
        if gap is None:
            continue
        family = family_id(chat[0]["content"])
        native = dict(task=TASK, comparison_row=comparison_row, human_pair_strength=strength,
                      human_pair_votes=votes, winner_position=2 if strength > 0 else 1,
                      winner_feedback_position=winner + 1, winner_votes=scores[winner], foil_votes=scores[1 - winner],
                      feedback_sha256=fingerprint([row["feedback1"], row["feedback2"]]))
        result = dict(source_row=i, source_id=str(i), family=family, messages=chat, category="preference",
                      chosen=chosen, rejected=replies[1 - winner], native=native)
        rank = (-gap, fingerprint([spec["revision"], i]))
        if family not in parents or rank < parents[family][0]:
            parents[family] = (rank, result)
    for _, row in parents.values():
        yield row
