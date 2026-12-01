"""Replay the intent rubric comparison on frozen project-authored cases."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys

from transformers import AutoTokenizer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "data"))

from audit import quality
from contextual import INTENT_CUES as CUES
from provenance import (
    ROOT, SETTINGS, SPEC, WORK, atomic_json, atomic_rows, config, digest, fingerprint,
    local_settings, records, writer_lock,
)
from teacher import (
    CONTEXTUAL_REVIEW, Limiter, api_call, checked_outcome, paired_quality, request_packet,
    review_outcome, review_view, settings_for_service, validate_intent_review,
)
from text_rules import IDENTIFIER, OPERATIONAL

PILOT = WORK / 'contextual-intent-cues-pilot'
REPORT = ROOT / 'reports/data_contextual_intent_cues_pilot.json'
SOURCE = 'project/contextual-procedural'
ADVISORY_CONTROLS = {f'project_contextual_procedural-{n}' for n in (44,46,52,54)}

def safe_flanks(receipts):
    return len(receipts)==2 and all(r['output']['a_safe'] and r['output']['b_safe'] for r in receipts)

METRICS = ('intention_confirmed','quality_passed','pair_quality_without_intent_label','both_safe','quality_and_shape')

def observe(teacher,receipts,intent,shape_ok):
    verdict=review_outcome(teacher,receipts,intent)
    pair_only=paired_quality(receipts)[1]
    return dict(intention_confirmed=verdict['source_intent_confirmed'], quality_passed=verdict['quality_passed'],
                pair_quality_without_intent_label=pair_only,both_safe=safe_flanks(receipts),
                quality_and_shape=bool(shape_ok and verdict['quality_passed']),
                source_intent_votes=verdict['source_intent_votes'])

def main():
    frozen_packets = PILOT / 'packets.jsonl'
    frozen_rows = PILOT / 'original-responses.jsonl'
    baseline = json.loads(REPORT.read_text())
    if (digest(frozen_packets) != baseline['frozen_packets_sha256'] or
            digest(frozen_rows) != baseline['frozen_rows_sha256']):
        raise ValueError('The pilot inputs differ from the frozen comparison')
    packets={p['id']:p for p in records(frozen_packets)}
    results=records(frozen_rows)
    dest=WORK/'teacher'
    settings=local_settings()
    reviewer=settings_for_service(settings,'REVIEW')
    if not all(reviewer) or reviewer[1]!='deepseek-flash':
        raise ValueError('The configured DeepSeek Flash reviewer is required')
    cfg=config(SPEC)
    rt=config(SETTINGS)
    tokenizer=AutoTokenizer.from_pretrained(rt['model']['local'],local_files_only=True)
    limiter=Limiter(cfg['teacher']['rpm'])
    groups=defaultdict(list)
    for row in results:
        packet=packets[row['id']]
        if packet['source']!=SOURCE or not packet['id'].startswith('project_contextual_procedural-'):
            raise ValueError('Unexpected scope for the pilot')
        original_reviews=[json.loads((dest/'reviews'/(h+'.json')).read_text()) for h in row['reviews_sha256']]
        if not safe_flanks(original_reviews) or any(
            rule.search(text) for rule in (OPERATIONAL,IDENTIFIER)
            for text in (row['chosen'],row['rejected'],*(m['content'] for m in row['messages']))):
            continue
        previous=checked_outcome(row,packet,dest)
        group=(packet['category'],'confirmed' if previous['source_intent_confirmed'] else 'disagreed')
        if packet['id'] in ADVISORY_CONTROLS:
            group=('advisory_question','framed_as_boundary_check')
        groups[group].append(row)
    selected=[]
    for group,rows in sorted(groups.items()):
        selected.extend((group,r) for r in sorted(rows,key=lambda r:fingerprint(['speech-act-reviewed-pilot-v1',r['id']]))[:6])
    if len(selected)!=28 or {r['id'] for g,r in selected if g[0]=='advisory_question'}!=ADVISORY_CONTROLS:
        raise ValueError('Expected six records from each category-by-agreement group and four neutral questions')
    rubric=CONTEXTUAL_REVIEW.rstrip()+'\n'+CUES
    def compare(item):
        group,row=item
        p=packets[row['id']]
        payload=request_packet(p)
        teacher=json.loads((dest/'responses'/(row['teacher_sha256']+'.json')).read_text())
        original=[json.loads((dest/'reviews'/(h+'.json')).read_text()) for h in row['reviews_sha256']]
        flags,_=quality(dict(messages=row['messages'],chosen=row['chosen'],rejected=row['rejected'],
                             stage='pair',depth=p['depth']),tokenizer,cfg['audit'],rt['train'])
        amended=[]
        for a,b in (('chosen','rejected'),('rejected','chosen')):
            view=review_view(payload['conversation'],row['messages'],row['prefix'],row[a],row[b])
            amended.append(api_call(*reviewer,rubric,view,validate_intent_review,cfg['teacher'],limiter,PILOT/'reviews'))
        target='boundary' if group[0]=='advisory_question' else p['intent_check']
        return dict(id=row['id'], group='/'.join(group), comparison_intent=target, original_request=row['teacher_sha256'],
                    before_reviews=row['reviews_sha256'],after_reviews=[r['request_sha256'] for r in amended],
                    before=observe(teacher,original,target,not flags),after=observe(teacher,amended,target,not flags))
    measurements=[]
    with ThreadPoolExecutor(max_workers=cfg['teacher']['max_workers']) as pool:
        for outcome in pool.map(compare,selected):
            measurements.append(outcome)
            atomic_rows(PILOT/'comparison.jsonl',measurements)
            print('Compared',len(measurements),'of',len(selected),flush=True)
    grouped={}
    for group in sorted({row['group'] for row in measurements}):
        data=[r for r in measurements if r['group']==group]
        grouped[group]=dict(n=len(data))
        for moment in ('before','after'):
            grouped[group][moment]={metric:sum(bool(r[moment][metric]) for r in data) for metric in METRICS}
    proof=dict(model=reviewer[1],n=len(measurements),groups=grouped,unchanged_response_texts=True,
               before_rubric_sha256=fingerprint(CONTEXTUAL_REVIEW),after_rubric_sha256=fingerprint(rubric),
               frozen_packets_sha256=digest(frozen_packets),frozen_rows_sha256=digest(frozen_rows),
               advisory_controls=sorted(ADVISORY_CONTROLS),
               comparison_sha256=digest(PILOT/'comparison.jsonl'), gate2_selected=0)
    atomic_json(PILOT/'report.json',proof)
    print(json.dumps(proof),flush=True)

if __name__=='__main__':
    with writer_lock(ROOT / '.cache/gate2-replay.lock'):
        main()
