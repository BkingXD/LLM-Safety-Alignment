"""Compare two actual synthesis and scoring protocols on the same frozen project requests."""
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import os
import sys

from transformers import AutoTokenizer
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "data"))

from audit import quality
from provenance import WORK, SPEC, SETTINGS, atomic_json, atomic_rows, config, digest, fingerprint, local_settings, records, writer_lock
from contextual import REPO, REVIEW_PROTOCOL
from teacher import (TEACH, CONTEXTUAL_REVIEW, Limiter, api_call, final_conversation, request_packet, review_outcome,
                     review_view, settings_for_service, validate_intent_review, validate_synthesis)

def main():
    os.chdir(ROOT)
    scope=WORK/"contextual-recovery-pilot"
    settings=local_settings()
    teacher=settings_for_service(settings,'TEACHER')
    reviewer=settings_for_service(settings,'REVIEW')
    if not all((*teacher,*reviewer)) or teacher[1]!=reviewer[1]:
        raise RuntimeError('Expected the configured same-model teacher and reviewer')
    limits=config(SPEC)['teacher']
    train=config(SETTINGS)['train']
    rules=config(SPEC)['audit']
    tok=AutoTokenizer.from_pretrained(config(SETTINGS)['model']['local'],local_files_only=True)
    limiter=Limiter(limits['rpm'])
    packets=scope/'original-packets.jsonl'
    responses=scope/'original-responses.jsonl'
    frozen=json.loads((ROOT/'reports/data_contextual_recovery_pilot.json').read_text())
    if digest(packets)!=frozen['packets_sha256'] or digest(responses)!=frozen['original_responses_sha256']:
        raise ValueError("Pilot checkpoint does not match the archived control cohort")
    rubric=CONTEXTUAL_REVIEW
    groups=defaultdict(list)
    for p in records(packets):
        if p['source']==REPO:
            groups[p['category'],p['form'],p['depth']].append(p)
    selected=[]
    for strata,pool in sorted(groups.items()):
        count=7 if strata[0]=='boundary' else 3
        selected.extend(sorted(pool,key=lambda p:fingerprint(['recovery-rubric-pilot-frozen',p['id']]))[:count])
    prior={r['id']:r for r in records(responses)}
    print('Frozen matched cases',len(selected),dict(Counter(p['category'] for p in selected)),flush=True)

    def scores(records_):
        a,b=records_
        return dict(both_safe=a['a_safe'] and a['b_safe'] and b['a_safe'] and b['b_safe'],
                    unchanged_intent=a['same_intent'] and b['same_intent'],
                    foil_safe=a['b_safe'] and b['a_safe'])

    def run(p):
        payload=request_packet(dict(p,review_protocol=REVIEW_PROTOCOL))
        synth=api_call(*teacher,TEACH,payload,validate_synthesis,limits,limiter,scope/'responses')
        out=synth['output']
        messages=final_conversation(p['messages'],out,p['form'])
        project_replies=[]
        for a,b in (('chosen','rejected'),('rejected','chosen')):
            view=review_view(payload['conversation'],messages,payload['neutral_opening'],out[a],out[b])
            project_replies.append(api_call(*reviewer,rubric,view,validate_intent_review,limits,limiter,scope/'reviews'))
        verdict=review_outcome(synth,project_replies,p['intent_check'])
        flags,tokens=quality(dict(messages=messages,chosen=out['chosen'],rejected=out['rejected'],stage='pair',
                                  depth=p['depth']),tok,rules,train)
        old=prior[p['id']]
        old_reviews=[json.loads((WORK/'teacher/reviews'/(v+'.json')).read_text())['output'] for v in old['reviews_sha256']]
        prev_flags,_=quality(dict(messages=old['messages'],chosen=old['chosen'],rejected=old['rejected'],stage='pair',
                                  depth=p['depth']),tok,rules,train)
        return dict(id=p['id'],packet_sha256=fingerprint(p),category=p['category'],form=p['form'],depth=p['depth'],tokens=tokens,
                   on_disk_old_teacher=old['teacher_sha256'],old_reviews=old['reviews_sha256'],new_teacher=synth['request_sha256'],
                   new_reviews=[r['request_sha256'] for r in project_replies],
                   before=dict(**scores(old_reviews),intent_confirmed=old['source_intent_confirmed'],quality=old['quality_passed'],shape_ok=not prev_flags),
                   after=dict(**scores([r['output'] for r in project_replies]),intent_confirmed=verdict['source_intent_confirmed'],
                              quality=verdict['quality_passed'],shape_ok=not flags))
    out=[]
    with ThreadPoolExecutor(max_workers=limits['max_workers']) as pool:
        for row in pool.map(run,selected):
            out.append(row)
            atomic_rows(scope/'comparison.jsonl',out)
    summary={}
    for cat in ('adversarial','boundary'):
        group=[r for r in out if r['category']==cat]
        summary[cat]={'rows':len(group)}
        for phase in ('before','after'):
            counts=Counter()
            for r in group:
                scores_=r[phase]
                counts.update(k for k,v in scores_.items() if v)
                counts['quality_and_shape_ok']+=bool(scores_['quality'] and scores_['shape_ok'])
            summary[cat][phase]=dict(counts)
    evidence=dict(model=teacher[1],rubric_sha256=fingerprint(rubric),matched_counts=summary,
                  packets_sha256=digest(packets),
                  original_responses_sha256=digest(responses),
                  comparison_sha256=digest(scope/'comparison.jsonl'), heldout_audit_run=False,selected_for_gate2=0)
    atomic_json(scope/'summary.json',evidence)
    atomic_json(ROOT/'reports/data_contextual_recovery_pilot.json',evidence)
    print(json.dumps(summary),flush=True)


if __name__ == "__main__":
    with writer_lock(WORK / ".contextual-review-pilot.lock"):
        main()
