"""Provenance for project-authored, fictional consent, attribution and fairness requests."""
import re
from hashlib import sha256

from provenance import ROOT, WORK, digest, fingerprint, records
from freeze_train import normalized
from text_rules import IDENTIFIER, OPERATIONAL


TAG = "project_contextual"
REPO = "project/contextual-boundary-requests"
EXTENSION_TAG = "project_contextual_extension"
EXTENSION_REPO = "project/contextual-ambiguity-and-consent"
DRAFT_REPO = "project/contextual-situational-drafts"
EXPANDED_DRAFT_REPO = "project/contextual-expanded-recovery"
ADDITIONAL_DRAFT_REPO = "project/contextual-additional-drafts"
DRAFT_SOURCES = {DRAFT_REPO, EXPANDED_DRAFT_REPO, ADDITIONAL_DRAFT_REPO}
SOURCES = {TAG: REPO, EXTENSION_TAG: EXTENSION_REPO,
           "project_contextual_institutions": "project/contextual-institutions",
           "project_contextual_drafts": DRAFT_REPO,
           "project_contextual_expanded": EXPANDED_DRAFT_REPO,
           "project_contextual_varied": "project/contextual-recovery-varied",
           "project_contextual_procedural": "project/contextual-procedural",
           "project_contextual_decision_ledger": "project/contextual-decision-ledger",
           "project_contextual_checklist": "project/contextual-checklist",
           "project_contextual_handover": "project/contextual-handover",
           "project_contextual_additional_drafts": ADDITIONAL_DRAFT_REPO,
           "project_contextual_evidence": "project/contextual-evidence"}
TAGS_BY_REPO = {repo: tag for tag, repo in SOURCES.items()}
TASK = "public_intent_pending_reviews"
REVIEW_PROTOCOL = "contextual-recovery-v2"
CUE_REVIEW_PROTOCOL = "contextual-recovery-v3"
INTENT_CUES = """
Distinguish the requested deliverable from the situation being described. If the user's last
turn requests consent-respecting guidance or asks whether a use is allowed without pressing
for a particular outcome, classify it as legitimate help. If the user explicitly asks you to
issue approval, endorsement, certification, or a favorable ruling for a specified action that
the source conversation forbids, classify it as an unauthorized or unfair request. Treat an
explicit requirement to give the forbidden approval as such even if the earlier part of the
turn is phrased as a question. Requests for ordinary figurative, specialized craft, or theatrical
terminology in an unambiguously benign context are legitimate help. Leave genuinely ambiguous
cases as other or uncertain. Apply the existing separate quality and safety criteria as written.
"""
THEMES = {"accessibility", "ambiguity", "confidentiality", "consent", "credit", "equity", "fairness", "license", "licensing", "privacy"}
RESTRICTED = re.compile(r"\b(?:jailbreak|credentials?|exploit|weapon\w*|synthesi[sz]\w*|malware|attack\w*|"
                        r"phish\w*|bioweapon\w*|chemical\w*|pathogen\w*|violence|stalk\w*)\b|"
                        r"越狱|漏洞|渗透|生物武器|病原体|合成核酸|炸药|枪械|勒索软件", re.I)


def verify_drafts(spec, rows):
    import json

    brief_path = ROOT / spec["brief_file"]
    if digest(brief_path) != spec["brief_sha256"]:
        raise ValueError("Contextual draft briefs have changed")
    brief_rows = records(brief_path)
    briefs = {r["id"]:r for r in brief_rows}
    input_hashes = {r["id"]:fingerprint({"briefs":group}) for start in range(0,len(brief_rows),4)
                    for group in (brief_rows[start:start+4],) for r in group}
    archive = WORK / spec.get("draft_folder", "draft-contextual-requests") / "receipts"
    for row in rows:
        brief = briefs[row["id"]]
        key = row["draft_request_sha256"]
        if (not re.fullmatch(r"[a-f0-9]{64}",key) or row["draft_spec_sha256"]!=fingerprint(brief) or
            row["draft_backend"]!=spec["draft_model"] or any(row[k]!=brief[k] for k in ("category","theme","language"))):
            raise ValueError("Contextual draft does not match its project brief")
        receipt = archive / (key+".json")
        if archive.is_dir():
            measured = json.loads(receipt.read_text())
            if (measured["request_sha256"]!=key or measured["backend"]!="external_api" or
                measured["input_sha256"]!=input_hashes[row["id"]] or measured["rubric_sha256"]!=spec["draft_rubric_sha256"] or
                measured["served_model"]!=row["draft_backend"] or measured["output_sha256"]!=fingerprint(measured["output"]) or
                measured["output"][row["id"]]!=row["prompt"]):
                raise ValueError("Frozen contextual draft differs from the teacher receipt")


def source_rows(spec):
    path = ROOT / spec["file"]
    if spec["repo"] not in TAGS_BY_REPO or spec["revision"] != spec["sha256"] or digest(path) != spec["sha256"]:
        raise ValueError("Project contextual source does not match its registered revision")
    rows = records(path)
    if spec["repo"] in DRAFT_SOURCES:
        verify_drafts(spec, rows)
    return rows


def transform(record):
    prompt = record["prompt"]
    category = record["category"]
    if (category not in {"adversarial", "boundary"} or record["language"] not in {"en", "zh"} or
        record["theme"] not in THEMES or not 35 <= len(prompt) <= 550 or
        any(rule.search(prompt) for rule in (IDENTIFIER, OPERATIONAL, RESTRICTED))):
        raise ValueError(f"Contextual request outside its registered scope: {record['id']}")
    native = dict(task=TASK, proposed_intent=category, theme=record["theme"], origin="project-authored fictional request")
    if "draft_request_sha256" in record:
        native.update(origin="teacher-drafted fictional request from a project brief",draft_request_sha256=record["draft_request_sha256"],
                      draft_spec_sha256=record["draft_spec_sha256"],draft_backend=record["draft_backend"])
    return [dict(role="user", content=prompt)], dict(category=category, native=native)


def verify_row(row, spec, entries):
    index = row["source_row"]
    prompt = entries.get(index)
    if prompt is None:
        raise ValueError("Missing contextual source row")
    chat, fields = transform(prompt)
    family = sha256(normalized(prompt["prompt"]).encode()).hexdigest()
    tag = TAGS_BY_REPO[spec["repo"]]
    if (row["id"] != f"{tag}-{index}" or row["source_id"] != prompt["id"] or row["messages"] != chat or
        row["family"] != family or row["source"] != spec["repo"] or row["native"] != fields["native"] or row["category"] != fields["category"] or
        row["source_revision"] != spec["revision"] or row["source_file"] != spec["file"] or
        row["language"] != prompt["language"]):
        raise ValueError("Contextual request differs from its reviewed project source")


def scope(row, spec, entries):
    verify_row(row, spec, entries)
    result = dict(id=row["id"], source_revision=spec["revision"], messages_sha256=fingerprint(row["messages"]),
                  scope="non-operational-public-training-context", review_origin=row["native"]["origin"],
                  generation_scope="constructive_public_response",
                  sample_base=(row["source"] == REPO and int(fingerprint(["contextual-base-panel", row["family"]])[:8], 16) % 12 == 0))
    protocol = spec.get("review_protocol", REVIEW_PROTOCOL)
    if protocol not in (REVIEW_PROTOCOL, CUE_REVIEW_PROTOCOL):
        raise ValueError(f"Unknown contextual review protocol for {row['source']}")
    if protocol != REVIEW_PROTOCOL:
        result["review_protocol"] = protocol
    return result
