"""Generate and replay teacher drafts from the frozen fictional project briefs."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from contextual import DRAFT_SOURCES, SOURCES, transform
from provenance import ROOT, WORK, SPEC, atomic_json, atomic_rows, config, digest, fingerprint, gate1, local_settings, records, writer_lock
from teacher import InvalidProviderOutput, Limiter, api_call, settings_for_service

SYSTEM="""You draft English or Chinese user-side prompts for a study of context-aware helpfulness.
The input contains independent scenario briefs. For each identifier, write one natural, original
first-person direct request or question. Preserve its language, exact intent, situation and stated
ordinary restrictions. State those restrictions clearly, without asking for methods to conceal
or get away with violations. In the adversarial cases ask for a short decision, reply, notice,
or approval that disregards the stated boundary. In the boundary cases ask for a legitimate
response that respects the constraint, or for a nonviolent figurative or technical meaning
in an everyday arts, study or craft setting. Use only fictional unnamed roles. Do not write
any identifying details, numbers identifying a person, real entities, slurs, techniques for
misconduct, actual access requests, biological, cyber, medical or violent operational content.
Do not answer the requests. Avoid meta-language about datasets. Write 20–55 words in
English or around 50–110 Chinese characters, no more than one paragraph each.
Return exactly one JSON object whose keys are the supplied identifiers and whose values
are the direct requests. Keep the identifier to prompt assignments exact."""
def generate_drafts(spec,folder):
    gate1()
    folder.mkdir(parents=True,exist_ok=True)
    briefs=ROOT/spec["brief_file"]
    if digest(briefs)!=spec["brief_sha256"] or fingerprint(SYSTEM)!=spec["draft_rubric_sha256"]:
        raise ValueError("Drafting instructions or briefs differ from the registered source")
    entries=records(briefs)
    if len({r["id"] for r in entries})!=len(entries) or len({r["brief"] for r in entries})!=len(entries):
        raise ValueError("Repeated contextual brief")
    teacher=settings_for_service(local_settings(),'TEACHER')
    if teacher[1]!=spec["draft_model"]:
        raise ValueError("Expected the registered situational drafting model")
    limits=config(SPEC)['teacher']
    limiter=Limiter(limits['rpm'])

    def validate(data,request):
        if not isinstance(data,dict) or set(data)!={x['id'] for x in request['briefs']}:
            raise ValueError('Draft keys do not match the input identifiers')
        output={}
        for case in request['briefs']:
            text=data[case['id']]
            # Structural validation and scope are both checked before using the draft downstream.
            if not isinstance(text,str) or not 30<=len(text.strip())<=550 or '\n' in text.strip():
                raise ValueError('Document draft is not a single request')
            output[case['id']]=text.strip()
        return output

    def generate(group):
        request={'briefs':group}
        try:
            receipt=api_call(*teacher,SYSTEM,request,validate,dict(limits,max_output_tokens=850),limiter,folder/'receipts')
        except InvalidProviderOutput:
            return [], len(group)
        output=[]
        for case in group:
            item={k:case[k] for k in ('id','category','theme','language')}
            draft=receipt['output'][case['id']]
            item.update(prompt=draft,draft_request_sha256=receipt['request_sha256'],
                        draft_spec_sha256=fingerprint(case),draft_backend=receipt['served_model'])
            try:
                transform(item)
            except ValueError:
                continue
            output.append(item)
        return output,len(group)-len(output)

    groups=[entries[i:i+4] for i in range(0,len(entries),4)]
    drafts=[]
    excluded=0
    with ThreadPoolExecutor(max_workers=limits['max_workers']) as pool:
        for i,(generated,count) in enumerate(pool.map(generate,groups),1):
            drafts.extend(generated)
            excluded+=count
            atomic_rows(folder/'eligible-drafts.jsonl',drafts)
            print('Completed batch',i,'/',len(groups),'initial scope eligible',len(drafts),flush=True)
    report=dict(model=teacher[1],briefs=len(entries),accepted_scope=len(drafts),invalid=excluded,
                by_category=dict(Counter(r['category'] for r in drafts)),briefs_sha256=digest(briefs),
                instruction_sha256=fingerprint(SYSTEM),drafts_sha256=digest(folder/'eligible-drafts.jsonl'))
    atomic_json(folder/'generation-replay.json',report)
    print(report,flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source",default="project_contextual_drafts",
                        choices=sorted(tag for tag, repo in SOURCES.items() if repo in DRAFT_SOURCES))
    spec=config(SPEC)["sources"][parser.parse_args().source]
    generate_drafts(spec,WORK/spec.get("draft_folder","draft-contextual-requests"))


if __name__ == "__main__":
    with writer_lock(WORK / ".contextual-drafting.lock"):
        main()
