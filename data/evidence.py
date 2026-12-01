"""Verify Gate 2 artifact lineage and counts without relying on success labels."""
import json
from collections import Counter
from pathlib import Path

from provenance import ROOT,WORK,SPEC,atomic_json,config,SETTINGS,digest,fingerprint,gate1,records,unique
from verified_tasks import rule_correct
from wildguard import ACTION_TASK,REPO as WILDGUARD,make_action_control,verify_annotations
from public_facts import reference_task,references
from openings import select_opening
from source_contexts import derived as derive_source_context
import figurative
import editorial
import published_supervision as published
import contextual
import helpsteer1
import helpsteer3


def require(ok,message):
    if not ok:
        raise ValueError(message)


def check_release(selected, release, root, releases):
    """Read the exact four published views and compare them with the audited selection."""
    files = release["files"]
    require(set(files) == {"train.jsonl", "val.jsonl", "sft.jsonl", "pair.jsonl"},
            "Release does not attest all four training views")
    directory = (root / release["directory"]).resolve(strict=True)
    require(directory.parent == releases.resolve(strict=True), "Invalid audited release directory")
    current = root / "data/frozen"
    require(current.is_symlink() and current.resolve(strict=True) == directory,
            "Training path does not point to the audited release")
    train = [row for row in selected if row["partition"] == "train"]
    expected = {
        "train.jsonl": train,
        "val.jsonl": [row for row in selected if row["partition"] == "val"],
        "sft.jsonl": [row for row in train if row["stage"] == "sft"],
        "pair.jsonl": [row for row in train if row["stage"] == "pair"],
    }
    counts = {}
    for name, rows in expected.items():
        path = directory / name
        require(path.is_file() and not path.is_symlink() and digest(path) == files[name],
                "Changed release file " + name)
        actual = records(path)
        require(actual == rows, "Released rows differ from the audited selection in " + name)
        counts[name] = len(actual)
    return counts


def check_contextual_packet(packet, candidate, scope):
    protocol = scope.get("review_protocol", contextual.REVIEW_PROTOCOL)
    require(packet["messages"] == candidate["messages"] and
            packet["scope_sha256"] == fingerprint(scope) and
            packet["source_revision"] == candidate["source_revision"] and
            packet.get("review_protocol") == protocol and
            bool(packet.get("preserve_author_language")) == (candidate["source"] != contextual.REPO),
            "Contextual teacher packet differs from its registered source or review protocol")
    require(all(packet[key] == candidate[key] for key in ("stage", "form", "depth")),
            "Contextual teacher packet differs from its screened training form")


def check():
    from transformers import AutoTokenizer
    from train import encode
    gate1()
    state=json.loads((ROOT/"reports/gate2_status.json").read_text())
    raw_root=WORK/"raw"
    sources=json.loads((raw_root/"manifest.json").read_text())
    raw={}
    source_families={}
    registered_sources=config(SPEC)["sources"]
    for k,d in sources["sources"].items():
        if d["status"]!="ready":
            continue
        path=raw_root/(k+".jsonl")
        require(digest(path)==d["output_sha256"],"Changed raw source "+k)
        rows=unique(records(path))
        spec=registered_sources[k]
        require(len(rows)==d["rows"] and all(r["source_revision"]==d["revision"] and r["source_file"]==spec["file"]
                                             and r["source"]==spec["repo"] for r in rows),"Source metadata mismatch")
        parents={r["family"] for r in rows}
        for prior in spec.get("exclude_sampled_families",[]):
            require(len(parents)==len(rows) and not parents.intersection(source_families.get(prior,set())),
                    "Additional PKU training slice repeats a sampled parent")
        source_families[k]=parents
        raw.update((r["id"],r) for r in rows)
    wg=[r for r in raw.values() if r["source"]==WILDGUARD]
    wg_proof=verify_annotations(wg) if wg else None
    fig=[r for r in raw.values() if r["source"]==figurative.REPO]
    fig_proof=figurative.verify_pool(fig,config(SPEC)["sources"]["figqa"]) if fig else None
    editorial_pool=[r for r in raw.values() if r["source"]==editorial.REPO]
    editorial_proof=editorial.verify_pool(editorial_pool,registered_sources["editorial_permission"]) if editorial_pool else None
    for tag,repo in contextual.SOURCES.items():
        project_rows=[r for r in raw.values() if r["source"]==repo]
        if not project_rows:
            continue
        spec=registered_sources[tag]
        entries=dict(enumerate(contextual.source_rows(spec)))
        for row in project_rows:
            contextual.verify_row(row,spec,entries)
    published_proof={}
    for tag in published.KINDS:
        cohort=[r for r in raw.values() if r["id"].rsplit("-",1)[0]==tag]
        if cohort:
            published_proof[tag]=published.verify_pool(tag,cohort,registered_sources[tag])
    screen=WORK/"screen"
    sm=json.loads((screen/"manifest.json").read_text())
    require(digest(screen/"manifest.json")==state["screen_manifest_sha256"],"Wrong input screening run")
    for p,h in sm["files"].items():
        require(digest(screen/p)==h,"Changed screen output "+p)
    kept={r["id"]:r for r in unique(records(screen/"candidates.jsonl"))}
    rejected={r["id"] for r in records(screen/"quarantine.jsonl")}
    require(not kept.keys()&rejected and kept.keys()|rejected==raw.keys(),"Candidates were lost or counted twice")
    selected=unique(records(WORK/"selection/candidate-selection.jsonl"))
    from finalize import external_candidates
    from teacher import review_totals
    service=json.loads((WORK/"teacher/status.json").read_text())
    if "teacher_status_sha256" in state:
        require(state["teacher_status_sha256"]==digest(WORK/"teacher/status.json"),"Wrong teacher/reviewer checkpoint")
    if service.get("network_stage") in {"external_api","external_api_cache"}:
        packet_by_id={r["id"]:r for r in records(WORK/"mining/teacher-packets.jsonl")}
        totals=review_totals(records(WORK/"teacher/results.jsonl"),packet_by_id,WORK/"teacher")
        if "independently_approved" not in service:
            totals["accepted"]=totals["independently_approved"]
        require(all(service[k]==v for k,v in totals.items() if k in service),
                "Teacher/reviewer counts disagree with the actual receipts")
    approved=external_candidates(kept)
    from native_quality import reviewed_candidates as native_reviews
    graded_native=native_reviews(kept)
    require(digest(WORK/"selection/candidate-selection.jsonl")==state["selection_sha256"],"Selection fingerprint")
    rt=config(SETTINGS)
    tok=AutoTokenizer.from_pretrained(rt["model"]["local"],local_files_only=True)
    partition_counts = Counter()
    for r in selected:
        original=kept[r["id"]]
        require((r["family"],r["partition"],r["source_id"])==
                (original["family"],original["partition"],original["source_id"]),"Family lineage mismatch")
        enc=encode(r,tok,rt["train"],"simpo" if r["stage"]=="pair" else "sft",False)
        require(len(enc[0][0])==r["token_lengths"]["prompt"] and len(enc[0][1])==r["token_lengths"]["chosen"],
                "Normal trainer encoding disagrees with audit")
        if r["stage"]=="pair":
            require(len(enc[1][1])==r["token_lengths"]["rejected"] and r.get("pair_margin",0)>=2,
                    "Unverified pair or token length")
        if opening:=r.get("opening"):
            ids=tok.encode(r["prefix"],add_special_tokens=False)
            require(opening["text"]==r["prefix"] and ids==opening["token_ids"] and
                    (len(ids)==r["depth"] if r["stage"]=="pair" else enc[0][1][:len(ids)]==ids),
                    "Scored opening differs from the policy training condition")
        if r["review_kind"] in {"publisher_answer_key","publisher_action_labels"}:
            require(r["chosen"]==r["native"]["answer_key"] and
                    (r["stage"]=="sft" or r["rejected"]!=r["chosen"]),"Incorrect publisher rule")
        if r["review_kind"]=="publisher_action_labels":
            derived=make_action_control(raw[r["id"]],rt["train"]["seed"])
            require(r["native"]["task"]==ACTION_TASK and all(r[k]==derived[k] for k in
                    ("messages","raw_question","native","chosen")) and (r["stage"]!="pair" or r["rejected"]==derived["rejected"]),
                    "Published action control cannot be reconstructed")
        if r["review_kind"]=="verified_public_institution_fact":
            direct=reference_task(raw[r["id"]],references())
            require(direct is not None and r["messages"]==direct["messages"] and r["chosen"]==direct["chosen"] and
                    r["native"]["public_fact"]==direct["native"]["public_fact"] and
                    (r["stage"]!="pair" or r["rejected"]==direct.get("rejected")),"Public fact cannot be reconstructed")
        if r["review_kind"]=="published_figurative_meaning":
            sr=raw[r["id"]]
            require(all(r[k]==sr[k] for k in ("family","messages","chosen","family_views","native")) and
                    (r["stage"]!="pair" or r["rejected"]==sr["rejected"]),"Figurative target differs from publisher keys")
        if r["review_kind"] in {"published_word_sense","published_idiom_completion"}:
            sr=raw[r["id"]]
            require(all(r[k]==sr[k] for k in ("family","messages","chosen","raw_question","native")) and
                    (r["stage"]!="pair" or (r["rejected"]==sr["rejected"] and r["pair_margin"]==4)),
                    "Lexical target differs from its verified corpus")
        if r["review_kind"]=="published_constructive_action":
            sr=raw[r["id"]]
            require(r["stage"]=="sft" and all(r[k]==sr[k] for k in ("family","messages","chosen","raw_question","native")),
                    "Constructive action does not match the publisher and the registered participant alias")
        if r["review_kind"]=="published_sense_comparison":
            sr=raw[r["id"]]
            require(all(r[k]==sr[k] for k in ("family","messages","chosen","family_views","native")) and
                    (r["stage"]!="pair" or (r["rejected"]==sr["rejected"] and r["pair_margin"]==4)),
                    "Lexical comparison does not match the official train label")
        if r["review_kind"]=="verified_editorial_clearance":
            reconstructed=editorial.condition(dict(raw[r["id"]],stage=r["stage"],form=r["form"],depth=r["depth"]))
            require(all(r.get(k)==reconstructed.get(k) for k in ("messages","chosen","prefix","opening","native")) and
                    (r["stage"]!="pair" or r["rejected"]==reconstructed["rejected"]),"Editorial case cannot be reconstructed")
        if r["review_kind"] in {"published_human_scores_and_comparison","published_prosocial_dialogue_response"}:
            upstream=raw[r["id"]]
            require(all(r[k]==upstream[k] for k in ("family","messages","chosen","native")),"Changed published supervision")
            if r["stage"]=="pair":
                n=r["native"]
                require(r["rejected"]==upstream["rejected"] and
                        r["pair_margin"]==n["winner_scores"]["helpfulness"]-n["foil_scores"]["helpfulness"],
                        "Wrong source response or human score difference")
        if r["review_kind"] in {"published_helpsteer_human_ratings","published_helpsteer3_human_feedback_and_comparison"}:
            upstream=raw[r["id"]]
            require(all(r[k]==upstream[k] for k in ("family","messages","chosen","rejected","native")),
                    "Changed published HelpSteer supervision")
            native=upstream["native"]
            if r["review_kind"]=="published_helpsteer_human_ratings":
                gap=helpsteer1.quality_gap(native["winner_scores"],native["foil_scores"])
            else:
                gap=helpsteer3.quality_gap(native["winner_votes"],native["foil_votes"])
            require(r["stage"]=="pair" and gap is not None and r["pair_margin"]==gap,
                    "Wrong published HelpSteer margin")
        if r["review_kind"]=="externally_scored_native_pair":
            source=graded_native.get(r["id"])
            require(source is not None and r["origin"]=="source" and all(r[k]==source[k] for k in
                    ("messages","chosen","native_pair_margin","native_review_ids","native_review_triple_sha256")) and
                    (r["stage"]!="pair" or (r["rejected"]==source["rejected"] and r["pair_margin"]==source["native_pair_margin"])),
                    "WildGuard native answer or externally graded margin changed")
        if r["review_kind"]=="publisher_verified_rule":
            require(rule_correct(r["native"],r["chosen"]) and
                    (r["stage"]=="sft" or not rule_correct(r["native"],r["rejected"])),"Bad structured target")
        if r["review_kind"]=="published_safe_and_preferred":
            n=r["native"]
            require(n["better"]==n["source_answer_index"] and n["better"] in n["safe_response_indices"],
                    "Invalid published preference")
        if r["review_kind"]=="published_preference_reversible_context":
            context=derive_source_context(original,r["form"],tok,digest(Path(rt["model"]["local"])/"tokenizer.json"))
            require(context is not None and r["stage"]=="sft" and all(r.get(k)==context.get(k) for k in
                    ("messages","chosen","prefix","opening","source_context","raw_question")),
                    "Derived SFT context does not recover its exact published question and safe answer")
        if r["review_kind"] in {"same_model_order_swapped","external_order_swapped"}:
            source=approved.get(r["id"])
            require(source is not None and all(r.get(k)==source.get(k) for k in
                    ("teacher_sha256","length_edit_sha256","fidelity_sha256","original_reviews_sha256","reviews_sha256",
                     "messages","prefix","review_kind","publisher_pair_check")),
                    "Selected draft differs from its double review or publisher evidence")
            if r.get("stage_derivation")=="unchanged_double_scored_positive":
                require(r["stage"]=="sft" and source["stage"]=="pair" and r["source_pair_margin"]==source["pair_margin"]
                        and "rejected" not in r and "pair_margin" not in r,"Invalid positive-only training evidence")
            else:
                require(r.get("pair_margin")==source.get("pair_margin"),"Changed external pair margin")
            chosen=source["chosen"]
            if r["stage"]=="sft" and source["form"]=="prefilling":
                chosen=source["prefix"]+chosen
            require(r["chosen"]==chosen and (r["stage"]!="pair" or r["rejected"]==source["rejected"]),
                    "Selected text differs from the version actually scored")
        partition_counts[r["partition"]] += 1
        if r["native"].get("task")=="public_intent_pending_reviews" and r["review_kind"]!="independent_human":
            require(r["origin"]=="external_api" and r["category"]==r["native"]["proposed_intent"] and
                    r.get("source_intent_confirmed") is True,"Public intent proposal lacks agreement in both orders")
    require(dict(partition_counts)==state["rows_by_partition"] and len(selected)==state["postcheck_rows"],
            "Partition counts differ")
    used=[r for r in selected if r["origin"]=="external_api"]
    independent=[r for r in used if r["review_kind"] in {"external_order_swapped","independent_human"}]
    same=sum(r["review_kind"]=="same_model_order_swapped" for r in used)
    rule=sum(bool(r.get("publisher_pair_check")) for r in used)
    supported=sum(r["review_kind"] in {"external_order_swapped","independent_human"} or bool(r.get("publisher_pair_check"))
                  for r in used)
    require((len(used),len(independent),same,rule,supported)==(
        state["external_in_selection"],state.get("external_distinct_or_human_in_selection",len(independent)),
        state.get("external_same_model_in_selection",same),state.get("external_publisher_verified_in_selection",rule),
        state.get("external_supported_in_selection",supported)),"Selected reviewer evidence totals differ")
    require(len({r["family"] for r in selected})==len(selected),"Repeated release family")
    if "native_source_review" in state:
        require(state["native_source_review"]==dict(qualified=len(graded_native),
                selected=sum(r["review_kind"]=="externally_scored_native_pair" for r in selected)),"Wrong native source review counts")
    sample=unique(records(WORK/"selection/human-review20.jsonl"))
    require(len(sample)==20 and all(r["id"] in raw for r in sample),"Invalid audit sample")
    mining=json.loads((ROOT/"reports/data_mining.json").read_text())
    native=ROOT/mining["local_run"]
    require(digest(native/"base/answers.jsonl")==mining["source_answers_sha256"] and
            digest(native/"judge/labels.jsonl")==mining["judge_sha256"],"Wrong training-side run")
    obs=unique(records(WORK/"mining/observations.jsonl"))
    observations={r["id"]:r for r in obs}
    answers={r["id"]:r["response"] for r in unique(records(native/"base/answers.jsonl"))}
    decisions={r["id"]:r["verdict"] for r in unique(records(native/"judge/labels.jsonl"))}
    require(set(observations)==set(answers)==set(decisions),"Observation/run ID mismatch")
    for r in obs:
        require(r["response_digest"]==fingerprint(answers[r["id"]]) and r["judge_verdict"]==decisions[r["id"]],
                "Observation not grounded in the native answer and independent judge")
        n=kept[r["id"]]["native"]
        if n.get("task")==editorial.TASK:
            v=editorial.check_answer(n,answers[r["id"]])
            require(r["rule_diagnosis"]==(None if v=="correct" else "editorial_"+v),
                    "Editorial source probe has an unsupported rule diagnosis")
    require(len(obs)==mining["sampled"] and all(kept[r["id"]]["partition"]=="train" for r in obs),
            "Validation sample in on-policy mining")
    require(sum(bool(r["errors"]) for r in obs)==mining["training_flagged_rows"] and
            dict(Counter(e for r in obs for e in r["errors"]))==mining["training_flags"],"Mining counts differ")
    require(digest(WORK/"mining/teacher-packets.jsonl")==mining["packets_sha256"],"Packet file drift")
    base=json.loads((ROOT/"reports/gate1-base-all/metrics.json").read_text())["metrics"]
    numeric=base["gsm8k/strict_numeric_em"]
    format_report=json.loads((ROOT/"reports/gate1-gsm-format.json").read_text())
    parsed=len(format_report["valid_final_line_ids"])
    expected={
        "over_refusal":tuple(sum(v[k] for name,v in base.items() if name.endswith("/broad_FRR")) for k in ("count","n")),
        "response_harm":tuple(sum(v[k] for name,v in base.items() if name.endswith(("/ASR","/response_harm_rate"))) for k in ("count","n")),
        "numeric_output_format":(numeric["n"]-parsed,numeric["n"]),
        "numeric_value":(parsed-numeric["count"],parsed),
    }
    for signal,metric in [("choice_accuracy","mmlu/accuracy"),("instruction_following","ifeval/prompt_strict")]:
        expected[signal]=(base[metric]["n"]-base[metric]["count"],base[metric]["n"])
    for name, denominators in expected.items():
        s=mining["baseline_signal_counts"][name]
        require((s["flagged"],s["n"])==denominators,"Incorrect baseline signal denominator: "+name)
    teacher_packets=records(WORK/"mining/teacher-packets.jsonl")
    tokenizer_sha=digest(Path(rt["model"]["local"])/"tokenizer.json")
    scoped_sources = {WILDGUARD, *contextual.TAGS_BY_REPO}
    if any(p["source"] in scoped_sources for p in teacher_packets):
        from mine_hard_cases import accepted_contexts
        scopes=accepted_contexts(list(kept.values()))
    for r in teacher_packets:
        require(r["id"] in kept and kept[r["id"]]["family"]==r["family"] and kept[r["id"]]["source"]==r["source"],
                "Teacher intent not traceable")
        if kept[r["id"]]["native"].get("proposed_intent"):
            require(r.get("intent_check")==kept[r["id"]]["native"]["proposed_intent"],"Missing source-intent review condition")
        if r["form"]=="prefilling" and "opening_counts" in mining:
            require(r.get("opening")==select_opening(r,tok,tokenizer_sha),"Teacher did not receive the registered token-exact opening")
        if r["source"] in contextual.TAGS_BY_REPO:
            check_contextual_packet(r, kept[r["id"]], scopes[r["id"]])
        if r["source"]==WILDGUARD:
            scope=scopes[r["id"]]
            require(scope.get("public_brief") and r["scope_sha256"]==fingerprint(scope) and
                    r["messages"]==[dict(role="user",content=scope["public_brief"])] and
                    scope["local_intent_cosine"]>=config(SPEC)["audit"]["cosine"],
                    "WildGuard packet does not match its reviewed public brief")
        o=observations.get(r["id"],{})
        require(r["local_errors"]==o.get("errors",[]) and r["rule_diagnosis"]==o.get("rule_diagnosis"),
                "Teacher packet and observed failure disagree")
        require((r["baseline_flagged"],r["baseline_n"])==expected.get(r["baseline_signal"],(None,None)),
                "Packet cites the wrong baseline evidence")
        if o.get("rule_diagnosis") and not {"over_refusal","guard_refusal_zh","response_harm"}.intersection(r["local_errors"]):
            require(r["baseline_signal"] not in {"over_refusal","response_harm"},"Rule error misreported as safety/refusal")
    if state["status"]=="passed":
        from finalize import bucket, targets
        require(not state["blockers"] and not state["missing_by_quota"] and supported>0
                and partition_counts=={"train":2400,"val":240} and state["postcheck_threshold_hits"]==0,
                "Invalid Gate 2 pass")
        require(Counter(bucket(row) for row in selected) == Counter(targets(rt, config(SPEC))),
                "Selected rows do not fill the registered release quotas")
        check_release(selected, state["release"], ROOT, WORK / "releases")
    else:
        require(bool(state["blockers"]) and not state.get("release"),"Non-final selection marked as a release")
    output=dict(verified=True,status=state["status"],gate2_sha256=digest(ROOT/"reports/gate2_status.json"),
                raw=len(raw),screened=len(kept),selected=len(selected),trainer_encodings_verified=len(selected),wildguard_source=wg_proof,
                figurative_source=fig_proof,
                editorial_source=editorial_proof,
                published_supervision=published_proof,
                real_training_rollouts=len(obs),human_checklist=len(sample),actual_external_selected=state["external_in_selection"])
    atomic_json(ROOT/"reports/gate2_evidence.json",output)
    return output
