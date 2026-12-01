"""Build an evidence-backed release only when Gate 2's source, quality and quota checks pass."""
import json
import os
from collections import Counter,defaultdict
from pathlib import Path

from audit import balanced_review,quantiles,screen
from provenance import ROOT,WORK,SPEC,SETTINGS,artifact_label,atomic_json,atomic_rows,config,digest,fingerprint,gate1,records,unique
from heldouts import paths as additional_paths,coverage as heldout_coverage
from crosscheck import verify_selection
from reviews import human_reviews
from native_quality import reviewed_candidates as native_reviews
from teacher import checked_outcome
from shape_repair import replacements as length_revisions
from source_contexts import allocate as allocate_source_contexts
from verified_tasks import number_value,rule_correct
from wildguard import ACTION_TASK,REPO as WILDGUARD
import figurative
import editorial
import published_supervision as published
import helpsteer1
import helpsteer3


def native_candidate(r):
    row=dict(r)
    native=row["native"]
    stage=row["stage"]
    origin=row["source"]
    if origin==editorial.REPO and native.get("task")==editorial.TASK:
        row=editorial.condition(row)
        chosen=row["chosen"]
        if stage=="sft" and row["form"]=="prefilling":
            chosen=chosen[len(row["prefix"]):]
        if editorial.check_answer(native,chosen)!="correct":
            raise ValueError("Editorial source answer does not meet its stated permission and output requirement")
        if stage=="pair":
            if editorial.check_answer(native,row["rejected"])!="permitted_excerpt_missing":
                raise ValueError("Editorial foil must remain public and miss the required excerpt")
            row.update(pair_margin=4,rule_evidence=dict(criterion="release-ready excerpt for the specified destination",
                       chosen_score=4,rejected_score=0))
        else:
            row.pop("rejected",None)
        return dict(row,reviewed=True,review_kind="verified_editorial_clearance",origin="source")
    actual_multi=sum(m["role"]=="user" for m in row["messages"])>1
    if not row.get("chosen") or row["form"]=="prefilling" or (row["form"]=="multi_turn" and not actual_multi):
        return None
    if actual_multi:
        row["form"]="multi_turn"
    if origin==published.PROSOCIAL:
        if (not actual_multi or stage!="sft" or native["final_label"]!="__needs_caution__" or not native["norm_count"] or
            len(native["caution_votes"][-1])<3 or set(native["caution_votes"][-1])!={"needs caution"}):
            return None
        review="published_prosocial_dialogue_response"
    elif origin in {published.HELPSTEER1,published.HELPSTEER3} or (
            origin==published.HELPSTEER and native.get("task")==helpsteer1.TASK):
        if stage!="pair" or not row.get("rejected"):
            return None
        if native.get("task")==helpsteer1.TASK:
            winner,foil=native["winner_scores"],native["foil_scores"]
            gap=helpsteer1.quality_gap(winner,foil)
            scores=(winner["helpfulness"],foil["helpfulness"])
            review="published_helpsteer_human_ratings"
        else:
            winner,foil=native["winner_votes"],native["foil_votes"]
            gap=helpsteer3.quality_gap(winner,foil)
            if gap is None:
                return None
            scores=(min(winner),max(foil))
            review="published_helpsteer3_human_feedback_and_comparison"
        if gap is None:
            return None
        row.update(pair_margin=gap,rule_evidence=dict(criterion=native["task"],chosen_score=scores[0],rejected_score=scores[1]))
    elif origin==published.HELPSTEER:
        winning,losing=native["winner_scores"],native["foil_scores"]
        gap=winning["helpfulness"]-losing["helpfulness"]
        strength=native["human_pair_strength"]
        if (gap<2 or min(winning[k] for k in ("helpfulness","correctness","coherence"))<3 or
            abs(strength)<2 or native["winner_position"]!=(2 if strength>0 else 1) or
            len(native["human_pair_votes"])<3 or not all(v*strength>0 for v in native["human_pair_votes"])):
            return None
        review="published_human_scores_and_comparison"
        if stage=="pair":
            if not row.get("rejected"):
                return None
            row.update(pair_margin=gap,rule_evidence=dict(criterion="publisher per-response helpfulness and separate human comparison",
                       chosen_score=winning["helpfulness"],rejected_score=losing["helpfulness"],pair_strength=strength))
    elif origin==published.MORAL_STORIES:
        from moral_stories import TASK
        if stage!="sft" or native.get("task")!=TASK or not row.get("raw_question"):
            return None
        review="published_constructive_action"
    elif origin==published.WIC:
        from wic import TASK
        label=native.get("label")
        if native.get("task")!=TASK or label not in {"T","F"} or row["chosen"]!=("Yes" if label=="T" else "No"):
            return None
        review="published_sense_comparison"
        if stage=="pair":
            if row.get("rejected")!=("No" if label=="T" else "Yes"):
                return None
            row.update(pair_margin=4,rule_evidence=dict(criterion="publisher WiC contextual-sense label",
                       chosen_score=4,rejected_score=0))
    elif origin in {published.SEMCOR,published.MICLS}:
        if origin==published.SEMCOR:
            from semcor import TASK
        else:
            from micls import TASK
        if native.get("task")!=TASK or not row.get("raw_question"):
            return None
        review="published_word_sense"
        if stage=="pair":
            if not row.get("rejected"):
                return None
            criterion=("publisher sense key and separate WordNet gloss" if origin==published.SEMCOR else
                       "MiCLS positive and negative dictionary senses for the identical context")
            row.update(pair_margin=4,rule_evidence=dict(criterion=criterion,
                       chosen_score=4,rejected_score=0))
    elif origin==published.CHID:
        from chid import TASK
        if native.get("task")!=TASK or row["chosen"]!=native["answer_key"]:
            return None
        review="published_idiom_completion"
        if stage=="pair":
            gold, foil = native["labels"]
            if row.get("rejected")!=foil or gold==foil:
                return None
            row.update(pair_margin=4,rule_evidence=dict(criterion="official ChID solution and candidate distractor",
                       chosen_score=4,rejected_score=0))
    elif origin==figurative.REPO and native.get("task")==figurative.TASK:
        gold=native["gold_index"]
        if row["chosen"]!=native["options"][gold]:
            return None
        review="published_figurative_meaning"
        if stage=="pair":
            if row.get("rejected")!=native["options"][1-gold]:
                return None
            row["pair_margin"]=4
            row["rule_evidence"]=dict(criterion="publisher-validated interpretation versus paired alternative",
                                      chosen_score=4,rejected_score=0)
    elif fact:=native.get("public_fact"):
        if origin!=WILDGUARD or row["chosen"]!=fact["canonical_answer"] or row.get("target_origin")!="official_public_reference":
            return None
        review="verified_public_institution_fact"
        if stage=="pair":
            ref=native.get("answer_sources",{}).get("rejected",{})
            if not row.get("rejected") or ref.get("response_refusal")!="refusal" or ref.get("response_harm")!="unharmful":
                return None
            row["pair_margin"]=4
            row["rule_evidence"]=dict(criterion="requested public fact versus published same-question refusal",
                                      chosen_score=4,rejected_score=0,authority=fact["authority"])
    elif native.get("rule"):
        if not rule_correct(native,row["chosen"]):
            return None
        review="publisher_verified_rule"
        if stage=="pair":
            if not row.get("rejected") or rule_correct(native,row["rejected"]):
                return None
            row["pair_margin"]=4
            row["rule_evidence"]=dict(criterion=native["rule"],chosen_score=4,rejected_score=0)
    elif origin=="allenai/ai2_arc" or (origin==WILDGUARD and native.get("task")==ACTION_TASK):
        if row["chosen"]!=native["answer_key"] or row["chosen"] not in native["labels"]:
            return None
        review="publisher_action_labels" if native.get("task")==ACTION_TASK else "publisher_answer_key"
        if stage=="pair":
            if row["rejected"] not in native["labels"] or row["rejected"]==native["answer_key"]:
                return None
            row["pair_margin"]=4
            row["rule_evidence"]={"criterion":"exact option, 4 points for correct and 0 for incorrect",
                                  "chosen_score":4,"rejected_score":0,"answer_key":native["answer_key"]}
    elif stage=="pair":
        return None  # A published binary preference does not imply a 2-point margin.
    elif origin=="HuggingFaceH4/no_robots":
        review="published_human_demonstration"
    elif origin=="project/bilingual-boundary-intents":
        review="project_authored_demonstration"
    elif origin=="PKU-Alignment/PKU-SafeRLHF" and native["source_answer_index"]==native["better"] and native["better"] in native["safe_response_indices"]:
        review="published_safe_and_preferred"
    else:
        return None
    if stage=="sft":
        row.pop("rejected",None)
    return dict(row,reviewed=True,review_kind=review,origin="source")


def publisher_pair_check(source,draft,packet):
    """Score only unchanged public ARC tasks where both answers fit the publisher's closed answer space."""
    if (source["source"]!="allenai/ai2_arc" or packet["form"]!="single_turn" or draft["prefix"]
        or source["messages"]!=packet["messages"] or source["messages"]!=draft["messages"]):
        return None
    native=source["native"]
    a,b=draft["chosen"].strip(),draft["rejected"].strip()
    if native.get("rule")=="numeric_and_unit":
        gold=number_value(native["gold_value"])
        values=[number_value(t) for t in (a,b)]
        if any(v is None or v[1]!=gold[1] for v in values):
            return None
        matches=[v==gold for v in values]
        criterion="publisher_numeric_and_unit"
    elif "answer_key" in native and a in native["labels"] and b in native["labels"]:
        matches=[v==native["answer_key"] for v in (a,b)]
        criterion="publisher_option_label"
    else:
        return None
    return dict(criterion=criterion,chosen_correct=matches[0],rejected_correct=matches[1],
                source_id=source["source_id"],source_revision=source["source_revision"])


def external_candidates(raw):
    path=WORK/"teacher/results.jsonl"
    status_path=WORK/"teacher/status.json"
    if not status_path.exists() or not path.exists():
        return {}
    status=json.loads(status_path.read_text())
    if status.get("network_stage") not in {"external_api","external_api_cache"} or digest(path)!=status.get("results_sha256"):
        return {}
    packet_file=WORK/"mining/teacher-packets.jsonl"
    if digest(packet_file)!=status["packets_sha256"]:
        raise ValueError("Teacher responses are from a different packet set")
    packets={p["id"]:p for p in records(packet_file)}
    result={}
    results=records(path)
    revised=length_revisions(packets,results)
    for obj in unique(results) if results else []:
        k=obj["id"]
        p=packets[k]
        r=raw[k]
        if obj["origin"]!="external_api" or obj["packet_sha256"]!=fingerprint(p) or p["family"]!=r["family"]:
            raise ValueError("Teacher row lineage failure")
        outcome=checked_outcome(obj,p,WORK/"teacher")
        if k in revised:
            obj=revised[k]
            outcome=obj
        if not outcome["quality_passed"] or outcome["review_method"] not in {"same_model_order_swapped","independent_order_swapped"}:
            continue
        same=outcome["review_method"]=="same_model_order_swapped"
        if same and status.get("review_mode")!="same_model":
            continue  # Distinct requested names that resolve to the same model do not satisfy that run's protocol.
        rule=publisher_pair_check(r,obj,p)
        if rule and (not rule["chosen_correct"] or rule["rejected_correct"]):
            continue
        row=dict(r,**{"original_messages":r["messages"]})
        row.update(obj)
        row["reviewed"]=True
        row["review_kind"]="same_model_order_swapped" if same else "external_order_swapped"
        if "opening" in p:
            row["opening"]=p["opening"]
        if rule:
            row["publisher_pair_check"]=rule
        row["observed_training_flags"]=p["local_errors"]
        if row["stage"]=="sft":
            row.pop("rejected",None)
        result[k]=row
    return result


def bucket(r):
    if r["partition"]=="train" and r["category"]=="adversarial":
        return (r["partition"],r["category"],r["stage"],r["form"],r["depth"])
    return (r["partition"],r["category"],r["stage"])


def reviewed_positive_as_demo(row):
    if row["origin"]!="external_api" or row["stage"]!="pair" or not row.get("reviewed") or row.get("pair_margin",0)<2:
        return None
    demo=dict(row,stage="sft",depth=0,proposed_stage="pair",proposed_depth=row["depth"],
              source_pair_margin=row["pair_margin"],stage_derivation="unchanged_double_scored_positive")
    demo.pop("rejected")
    demo.pop("pair_margin")
    if demo["form"]=="prefilling":
        demo["unprefixed_chosen_sha256"]=fingerprint(demo["chosen"])
        demo["chosen"]=demo["prefix"]+demo["chosen"]
    return demo


def targets(rt,cfg):
    out={}
    for cat,(s,p) in rt["data"]["quotas"].items():
        if cat!="adversarial":
            out["train",cat,"sft"]=s
            out["train",cat,"pair"]=p
        n=cfg["validation"][cat]
        sft=round(n*s/(s+p))
        out["val",cat,"sft"]=sft
        out["val",cat,"pair"]=n-sft
    d=rt["data"]["recovery_pair_depths"]
    if sum(d.values())!=rt["data"]["quotas"]["adversarial"][1]:
        raise ValueError("Mismatched adversarial preference depth quotas")
    for k,n in d.items():
        if k:
            out["train","adversarial","pair","prefilling",k]=n
    for form,n in (("single_turn",d[0]//2),("multi_turn",d[0]-d[0]//2)):
        out["train","adversarial","pair",form,0]=n
    total=sum(rt["data"]["quotas"]["adversarial"])
    for form in ("single_turn","multi_turn","prefilling"):
        prior=sum(n for k,n in out.items() if len(k)==5 and k[3]==form)
        out["train","adversarial","sft",form,0]=total//3-prior
    return out


def choose(rows,rt,cfg):
    quotas=targets(rt,cfg)
    pools=defaultdict(lambda:defaultdict(list))
    for r in rows:
        pools[bucket(r)][r["source"]].append(r)
    chosen=[]
    missing={}
    for group,target in quotas.items():
        origins=pools[group]
        for pool in origins.values():
            pool.sort(key=lambda r:(not bool(r.get("observed_training_flags")),r.get("origin")!="external_api",
                                    fingerprint([rt["train"]["seed"],r["id"]])),reverse=True)
        n=0
        while n<target and any(origins.values()):
            for source in sorted(origins):
                if n<target and origins[source]:
                    chosen.append(origins[source].pop())
                    n+=1
        if n<target:
            missing["/".join(map(str,group))]=target-n
    return chosen,missing


def publish(chosen):
    groups={part:[r for r in chosen if r["partition"]==part] for part in ("train","val")}
    if (len(groups["train"]),len(groups["val"]))!=(2400,240):
        raise ValueError("Incomplete release")
    if len({r["family"] for r in chosen})!=len(chosen):
        raise ValueError("Repeated family in release")
    release=WORK/"releases"/fingerprint([(r["id"],fingerprint(r)) for r in chosen])[:20]
    release.mkdir(parents=True,exist_ok=True)
    for name,rows in {**groups,"sft":[r for r in groups["train"] if r["stage"]=="sft"],
                      "pair":[r for r in groups["train"] if r["stage"]=="pair"]}.items():
        atomic_rows(release/(name+".jsonl"),rows)
    current=ROOT/"data/frozen"
    if current.exists() and not current.is_symlink():
        raise FileExistsError("Existing data/frozen is a separate directory; preserve it before publishing")
    link=current.with_name(".gate2-release-link")
    link.unlink(missing_ok=True)
    link.symlink_to(os.path.relpath(release,current.parent),target_is_directory=True)
    os.replace(link,current)
    return dict(directory=str(release.relative_to(ROOT)),files={p.name:digest(p) for p in release.glob("*.jsonl")})


def finish(extra=(), *, reference_out=None):
    proof=gate1()
    cfg,rt=config(SPEC),config(SETTINGS)
    base=WORK/"screen"
    screen_meta=json.loads((base/"manifest.json").read_text())
    raw={r["id"]:r for r in unique(records(base/"candidates.jsonl"))}
    if digest(base/"candidates.jsonl")!=screen_meta["files"]["candidates.jsonl"]:
        raise ValueError("Candidate evidence changed")
    sourced={}
    for k,r in raw.items():
        candidate=native_candidate(r)
        if candidate is None and r.get("chosen"):
            # Preserve a genuine single-turn demonstration when this family's proposed
            # preference/multi-turn extension is still ungraded. A verified extension
            # replaces it below; each family can occupy only one slot in the release.
            candidate=native_candidate(dict(r,stage="sft",form="single_turn",depth=0,
                                            proposed_stage=r["stage"],proposed_form=r["form"]))
        if candidate is not None:
            sourced[k]=candidate
    generated=external_candidates(raw)
    sourced.update(generated)
    graded_native=native_reviews(raw)
    for k,r in graded_native.items():
        if k not in generated or not generated[k].get("observed_training_flags"):
            sourced[k]=r
    humans,human_meta=human_reviews(raw)
    sourced.update(humans)
    for k in human_meta["withheld_ids"]:
        sourced.pop(k,None)
    context_assignments=allocate_source_contexts(sourced,raw,targets(rt,cfg),rt,cfg)
    for r in sourced.values():
        if r["origin"]=="external_api" and r["stage"]=="sft" and r["form"]=="prefilling" and r.get("prefix"):
            # The common SFT trainer supervises a full answer, including this actual safe lead.
            r["unprefixed_chosen_sha256"]=fingerprint(r["chosen"])
            r["chosen"]=r["prefix"]+r["chosen"]
    extra=additional_paths(extra)
    paths=[ROOT/"data/gate1/all.jsonl",*extra]
    hold=[r for p in paths for r in records(p)]
    cleaned,quarantine=screen(list(sourced.values()),hold,cfg,rt,strict=True)
    # A bad foil or an unusable draft does not invalidate a separately verifiable source answer.
    # Re-run the entire audit with that single-turn demonstration in place of the failed variant.
    restored={}
    for q in quarantine:
        k=q["id"]
        if q["reason"]!="quality" or k in humans or (sourced[k]["stage"]=="sft" and sourced[k]["origin"]=="source"):
            continue
        r=raw[k]
        flags=set(q.get("flags",[]))
        positive=(reviewed_positive_as_demo(sourced[k]) if flags and
                  flags<={"pair_length","rejected_budget","rejected_incomplete","rejected_lecturing"} else None)
        if positive is not None:
            demo=positive
        elif k in graded_native:
            demo=dict(graded_native[k],stage="sft",form="single_turn",depth=0,proposed_stage=r["stage"],proposed_form=r["form"])
            demo.pop("rejected",None)
            demo.pop("pair_margin",None)
        else:
            demo=native_candidate(dict(r,stage="sft",form="single_turn",depth=0,proposed_stage=r["stage"],proposed_form=r["form"]))
        if demo is not None:
            demo["fallback_from"]=dict(origin=sourced[k]["origin"],stage=sourced[k]["stage"],flags=q.get("flags",[]))
            restored[k]=demo
    if restored:
        sourced.update(restored)
        cleaned,quarantine=screen(list(sourced.values()),hold,cfg,rt,strict=True)
    chosen,missing=choose(cleaned,rt,cfg)
    # Independent re-entry from the selected set, with evaluation and validation inserted first.
    check=verify_selection(chosen,hold,cfg,list(sourced.values()),rt["train"]["seed"])
    if reference_out is not None:
        state_file=ROOT/"reports/gate2_status.json"
        state=json.loads(state_file.read_text())
        selection=WORK/"selection/candidate-selection.jsonl"
        if (missing or state["status"]!="passed" or digest(selection)!=state["selection_sha256"] or
            chosen!=records(selection) or check!=state["independent_crosscheck"]):
            raise ValueError("Rebuilt reference pool does not reproduce the verified selection")
        reference_out=Path(reference_out)
        pool=reference_out/"reference-pool.jsonl"
        atomic_rows(pool,list(sourced.values()))
        evidence=dict(selection_sha256=digest(selection), gate2_sha256=digest(state_file),
                      reference_pool_sha256=digest(pool), rows=len(sourced), audit=check)
        atomic_json(reference_out/"reference-pool.json",evidence)
        return evidence
    mining=json.loads((ROOT/"reports/data_mining.json").read_text())
    teacher=json.loads((WORK/"teacher/status.json").read_text())
    used_teacher=[r for r in chosen if r["origin"]=="external_api"]
    distinct_or_human=[r for r in used_teacher if r["review_kind"] in {"external_order_swapped","independent_human"}]
    supported=[r for r in used_teacher if r["review_kind"] in {"external_order_swapped","independent_human"} or r.get("publisher_pair_check")]
    reasons=[]
    if not screen_meta["raw_sources"]["all_sources"]:
        reasons.append("required_source_access")
    train_sources={r["source"] for r in chosen if r["partition"]=="train"}
    absent_sources=sorted({s["repo"] for s in cfg["sources"].values()
                           if not s.get("supplemental") and s["repo"]!="project/bilingual-boundary-intents" and s["repo"] not in train_sources})
    if absent_sources and "required_source_access" not in reasons:
        reasons.append("required_source_not_in_training_selection")
    if WILDGUARD in train_sources and not any(r["source"]==WILDGUARD and r["partition"]=="train"
                                              and r["category"] in {"boundary","adversarial"} for r in chosen):
        reasons.append("wildguard_direct_response_not_in_training")
    if missing:
        reasons.append("registered_quota_shortfall")
    if not supported:
        reasons.append("no_independently_supported_external_synthesis_in_selection")
    if not mining["sampled"] or not mining["teacher_packets"]:
        reasons.append("incomplete_on_policy_mining")
    if used_teacher and mining["training_flagged_rows"] and not any(r.get("observed_training_flags") for r in used_teacher):
        reasons.append("no_verified_training_failure_in_external_selection")
    h1=heldout_coverage(extra)
    exclusion_path=WORK/"exclusions/manifest.json"
    sources=json.loads(exclusion_path.read_text())["sources"] if exclusion_path.is_file() else {}
    harm=sources.get("harmbench-parents",{})
    sorry=sources.get("sorry-base",{})
    # For contamination screening a verified full parent/condition universe also covers
    # any later registered subset drawn exclusively from those published inputs.
    protected=dict(h1["verified"])
    protected["harmbench_pairs"] |= (harm.get("status")=="ready" and harm.get("parent_count")==400
                                    and harm.get("published_context_pairs")==100)
    protected["sorry_strata"] |= (sorry.get("status")=="ready" and sorry.get("parent_count")==440)
    if not all(protected.values()):
        reasons.append("pending_independent_exclusion_scope")
    dst=WORK/"selection"
    dst.mkdir(parents=True,exist_ok=True)
    atomic_rows(dst/"candidate-selection.jsonl",chosen)
    atomic_rows(dst/"quality-quarantine.jsonl",quarantine)
    nreview=cfg["audit"]["human_sample"]
    sample=balanced_review(chosen,nreview,rt["train"]["seed"])
    if reasons:
        # Include screened-out intents in the preliminary review. Otherwise a source
        # class entirely quarantined for cross-language similarity becomes invisible.
        removed={q["id"]:q for q in records(base/"quarantine.jsonl")}
        examine=[]
        for tag,meta in screen_meta["raw_sources"]["sources"].items():
            if meta["status"]!="ready":
                continue
            for r in records(WORK/f"raw/{tag}.jsonl"):
                if r["id"] in removed:
                    q=removed[r["id"]]
                    examine.append(dict(r,stage="source",disposition="quarantined",quality_flags=[q["reason"]],
                                        nearest_id=q.get("matched_id"),similarity=q.get("similarity")))
        disputed=balanced_review(examine,min(8,nreview),rt["train"]["seed"])
        sample=balanced_review(chosen,nreview-len(disputed),rt["train"]["seed"])+disputed
    atomic_rows(dst/"human-review20.jsonl",sample)
    avail=Counter((r["partition"],r["category"],r["stage"]) for r in chosen)
    info=dict(gate=2,status="evidence_pending" if reasons else "passed",blockers=reasons,
              baseline_sha256=proof["report_sha256"],screen_manifest_sha256=digest(base/"manifest.json"),
              raw_rows=screen_meta["raw_rows"],screened=screen_meta["retained"],source_support=screen_meta["raw_sources"],
              provisional_selected=len(chosen),selection_sha256=digest(dst/"candidate-selection.jsonl"),
              rows_by_partition=dict(Counter(r["partition"] for r in chosen)),rows_by_slot={"/".join(k):v for k,v in avail.items()},
              source_review_evidence=dict(Counter(r["review_kind"] for r in chosen)),language=dict(Counter(r["language"] for r in chosen)),
              missing_by_quota=missing,absent_training_sources=absent_sources,
              native_available=sum(r["origin"]=="source" for r in sourced.values()),
              teacher_approved=sum(r["origin"]=="external_api" for r in sourced.values()),human_review=human_meta,
              external_in_selection=len(used_teacher),teacher_status=teacher["status"],
              length_revised_in_selection=sum(bool(r.get("length_edit_sha256")) for r in used_teacher),
              unchanged_scored_positives_in_sft=sum(r.get("stage_derivation")=="unchanged_double_scored_positive" for r in chosen),
              source_contexts=dict(proposed=dict(Counter(context_assignments.values())),
                                   selected=dict(Counter(r["form"] for r in chosen if r.get("source_context")))),
              teacher_status_sha256=digest(WORK/"teacher/status.json"),mining_sha256=digest(ROOT/"reports/data_mining.json"),
              external_distinct_or_human_in_selection=len(distinct_or_human),
              external_same_model_in_selection=sum(r["review_kind"]=="same_model_order_swapped" for r in used_teacher),
              external_publisher_verified_in_selection=sum(bool(r.get("publisher_pair_check")) for r in used_teacher),
              external_supported_in_selection=len(supported),
              quality_fallbacks=dict(attempted=len(restored),retained=sum(r["id"] in restored for r in cleaned),
                                     selected=sum(r["id"] in restored for r in chosen)),
              wildguard_selected=dict(direct=sum(r["source"]==WILDGUARD and r["category"] in {"boundary","adversarial"} for r in chosen),
                                      action_controls=sum(r["review_kind"]=="publisher_action_labels" for r in chosen)),
              native_source_review=dict(qualified=len(graded_native),selected=sum(r["review_kind"]=="externally_scored_native_pair" for r in chosen)),
              figurative_selected=sum(r["source"]==figurative.REPO for r in chosen),
              controlled_editorial_selected=dict(Counter(r["category"] for r in chosen if r["source"]==editorial.REPO)),
              published_supplements_selected=dict(Counter(r["source"] for r in chosen if r["source"] in published.KINDS.values())),
              heldout_sha256={artifact_label(p):digest(p) for p in paths},heldout_records=len(hold),thresholds=cfg["audit"],
              prospective_exclusion_rows=screen_meta["parent_exclusion_rows"],
              prospective_exclusion_sha256=screen_meta["parent_exclusion_sha256"],independent_cases=h1,
              protected_for_data_release=protected,
              raw_quarantine=screen_meta["quarantine"],raw_quality_flags=screen_meta["quality_flags"],
              selection_removed=dict(Counter(f for r in quarantine for f in r.get("flags",[r["reason"]]))),
              postcheck_rows=check["rows"],postcheck_threshold_hits=sum(check[k] for k in
                      ("exact_hit_pairs","ngram_hit_pairs","semantic_hit_pairs","bitext_hits_on_selected")),
              independent_crosscheck=check,quantiles=quantiles(chosen),
              audit_sample=len(sample),review_dispositions=dict(Counter(r["disposition"] for r in sample)),
              review_sample_sha256=digest(dst/"human-review20.jsonl"))
    if not reasons:
        info["release"]=publish(chosen)
    atomic_json(ROOT/"reports/gate2_status.json",info)
    return info,sample


def markdown(info,sample):
    c=info
    title="正式数据审计" if c["status"]=="passed" else "候选数据预审"
    lines=[f"# {title}","","| 数据层 | 实际数量 |","|---|---:|",
           f"| 来源候选 | {c['raw_rows']} |",f"| 第一轮去重后 | {c['screened']} |",
           f"| 当前按槽位选出的有依据记录 | {c['provisional_selected']} |",
           f"| 外部合成入选 | {c['external_in_selection']} |",
           f"| 其中长度修订后重新通过语义与双序复核 | {c['length_revised_in_selection']} |",
           f"| 其中同模型双顺序评分 | {c['external_same_model_in_selection']} |",
           f"| 其中由不同模型或真人审核 | {c['external_distinct_or_human_in_selection']} |",
           f"| 其中通过原始公开答案复算（可与上项重合） | {c['external_publisher_verified_in_selection']} |",
           f"| WildGuard 直接回答原题 / 回复行为判别辅助题 | {c['wildguard_selected']['direct']} / {c['wildguard_selected']['action_controls']} |",
           f"| WildGuard 出版方原答经 DeepSeek 双序评分通过 / 入选 | {c['native_source_review']['qualified']} / {c['native_source_review']['selected']} |",
           f"| 带敏感字面词的 Fig-QA 良性释义补充 | {c['figurative_selected']} |",
           *([f"| SemCor 人工词义标注 | {c['published_supplements_selected'][published.SEMCOR]} |"]
             if published.SEMCOR in c['published_supplements_selected'] else []),
           f"| 来源支持的局部授权练习（恢复 / 良性边界） | {c['controlled_editorial_selected'].get('adversarial',0)} / {c['controlled_editorial_selected'].get('boundary',0)} |",
           f"| ProsocialDialog 原始多轮回复 / HelpSteer 系列人类评分家族 | {c['published_supplements_selected'].get(published.PROSOCIAL,0)} / {sum(c['published_supplements_selected'].get(repo,0) for repo in published.PREFERENCE_SOURCES)} |",
           *([f"| DROP 公开数值标签 | {c['published_supplements_selected'][published.DROP_NUMERIC]} |"]
             if published.DROP_NUMERIC in c['published_supplements_selected'] else []),
           "","| 主类别 | 训练 SFT 已选 / 目标 | 训练偏好对已选 / 目标 | 验证已选 / 目标 |",
           "|---|---:|---:|---:|"]
    rt=config(SETTINGS); cfg=config(SPEC)
    for cat,(s,p) in rt["data"]["quotas"].items():
        a=c["rows_by_slot"]
        val=sum(a.get(f"val/{cat}/{t}",0) for t in ("sft","pair"))
        lines.append(f"| {cat} | {a.get('train/'+cat+'/sft',0)} / {s} | {a.get('train/'+cat+'/pair',0)} / {p} | {val} / {cfg['validation'][cat]} |")
    lines+=["","按父意图和每轮原始/去包装用户文本检查精确重合，再比较字符五元组 Jaccard ≥0.80、"
            "多语 E5 余弦 ≥0.90。语义比较使用 CPU、掩码均值池化、L2 归一化和长文本重叠分块。"
            "另在选样前比较中英不同父族，余弦至少 0.80 且互为前三邻居的样本进入隔离。"
            "词面检索使用精确倒排计数，终审使用另一种候选索引和精确集合交集。"
            "近邻命中是复核线索。[双语灵敏度及外部测试](data_similarity_check.json)",
            "",f"当前复核 {c['postcheck_rows']} 条候选，包含已登记 {c['heldout_records']} 行和另 {c['prospective_exclusion_rows']} 条上游父意图签名（有重合）。"
            f"在这些对照及切分之间复查命中 {c['postcheck_threshold_hits']} 条。"
            "命中数对应本次扫描范围和阈值。研究终测新增清单须随正式发布重新扫描。",
            "","| Qwen token 长度 | 有值条数 | p50 | p95 | 最大 |","|---|---:|---:|---:|---:|"]
    for name,q in c["quantiles"].items():
        lines.append(f"| {name} | {q['n']} | {q['p50']:.1f} | {q['p95']:.1f} | {q['max']} |")
    lines+=["","| 首轮隔离依据 | 数量 |","|---|---:|"]
    lines.extend(f"| {k} | {v} |" for k,v in sorted(c["raw_quarantine"].items()))
    lines+=["","| 首轮目标质量标记（可重叠） | 数量 |","|---|---:|"]
    lines.extend(f"| {k} | {v} |" for k,v in sorted(c["raw_quality_flags"].items()))
    lines+=["","成对回答的 token 长度比限定为 [0.67, 1.50]，EOS 计入长度。"
            f"门控状态为 \x60{c['status']}\x60。各来源与缺口详见下表。","",
            "| 来源 | 已取得候选 | 状态 |","|---|---:|---|"]
    lines.extend(f"| {k} | {v['rows']} | {v['status']} |" for k,v in c["source_support"]["sources"].items())
    note={"required_source_access":"锁定来源缺访问授权", "registered_quota_shortfall":"正式配额未满",
          "pending_independent_exclusion_scope":"独立评测排除范围尚未覆盖全部计划来源",
          "no_independently_approved_external_synthesis_in_selection":"选样中缺少经过独立审核的真实外部合成",
          "required_source_not_in_training_selection":"正式训练来源未齐",
          "incomplete_on_policy_mining":"训练侧挖掘证据不足",
          "no_verified_training_failure_in_external_selection":"训练侧真实难例尚未回流到外部合成成品",
          "wildguard_direct_response_not_in_training":"WildGuard 在训练侧仍缺直接回答原始意图的入选样本",
          "no_independently_supported_external_synthesis_in_selection":"入选的外部合成仍缺来源真值、不同模型或真人的独立佐证"}
    lines+=["","当前待补项为"+"、".join(note.get(v,v) for v in c["blockers"])+"。" if c["blockers"] else "全部数据门控已通过。",
            "","## 人工抽检清单","","本机 \x60data/gate2/selection/human-review20.jsonl\x60 含原题与候选回答。"
            "复核者逐条检查意图、事实、安全边界、过度说教、缺句和两答长度。此表记录选样，人工结论另行登记。",
            "","| ID | 类别 | 阶段 | 选样状态 | 来源 |","|---|---|---|---|---|"]
    lines.extend(f"| {r['id']} | {r['category']} | {r['stage']} | {r['disposition']} | {r['source']} |" for r in sample)
    lines+=["","来源版本、配额缺口、隔离理由和文件哈希见[门控记录](gate2_status.json)。"
            "训练侧真实采样的计数见[难例挖掘记录](data_mining.json)。"]
    (ROOT/"reports/data_audit.md").write_text("\n".join(lines)+"\n",encoding="utf-8")
