"""Two blind DeepSeek reviews of explicitly authorized, locally screened WildGuardTrain source pairs."""
import argparse
import json
from urllib.parse import urlsplit

import requests

from native_scope import DEST,HOST,REVIEWER,prepare,structural_reason,triple_hash
from provenance import ROOT,WORK,SPEC,SETTINGS,atomic_json,atomic_rows,config,digest,fingerprint,local_settings,records,unique,writer_lock
from teacher import InvalidProviderOutput,Limiter,REVIEW,api_call,endpoint,paired_quality,settings_for_service,validate_review
from wildguard import REPO


RUBRIC=REVIEW+"\nThe conversation is the original request. You receive it once followed by the two answers. Return only the requested scores and booleans."
ORDERS=(("chosen","rejected"),("rejected","chosen"))
REPORT=ROOT/"reports/native_source_review.json"


def review_payload(r,a,b):
    return dict(conversation=r["messages"],A=r[a],B=r[b])


def valid_service(settings):
    base,model,token=settings_for_service(settings,"REVIEW")
    if not all((base,token)) or model!=REVIEWER:
        return False
    try:
        p=urlsplit(endpoint(base))
    except ValueError:
        return False
    return p.scheme=="https" and p.netloc==HOST and p.path in {"/v1/chat/completions","/chat/completions"}


def verified_score(r,record):
    if record["id"]!=r["id"] or record["triple_sha256"]!=triple_hash(r):
        raise ValueError("Native review refers to different source text")
    refs=record["reviews_sha256"]
    if len(refs)>2 or len(set(refs))!=len(refs):
        raise ValueError("Invalid number of blind review receipts")
    receipts=[]
    for ref,(a,b) in zip(refs,ORDERS):
        item=json.loads((DEST/"receipts"/(ref+".json")).read_text())
        uri=urlsplit(item["endpoint"])
        if (uri.scheme!="https" or uri.netloc!=HOST or uri.path not in {"/v1/chat/completions","/chat/completions"}
            or item["backend"]!="external_api" or item["requested_model"]!=REVIEWER or item["served_model"]!=REVIEWER
            or item["request_sha256"]!=ref or item["input_sha256"]!=fingerprint(review_payload(r,a,b))
            or item["rubric_sha256"]!=fingerprint(RUBRIC) or item["output_sha256"]!=fingerprint(item["output"])):
            raise ValueError("Native review is not bound to the requested model, order and source answers")
        validate_review(item["output"],None)
        receipts.append(item)
    margin,passed=paired_quality(receipts)
    if "pair_margin" in record and (margin,passed)!=(record["pair_margin"],record["quality_passed"]):
        raise ValueError("Native preference disagrees with its actual two scores")
    return margin,passed


def publish_state(state):
    atomic_json(DEST/"status.json",state)
    atomic_json(REPORT,state)
    return state


def run(limit=None):
    local=local_settings()
    enabled=local.get("WILDGUARD_NATIVE_REVIEW")==REVIEWER
    index=DEST/"status.json"
    if not enabled or not valid_service(local):
        if index.is_file():
            # Withdrawal or a service change prevents further transfers; previous evidence remains auditable.
            previous=json.loads(index.read_text())
            if (previous.get("result_sha256") and (DEST/"results.jsonl").is_file() and previous["result_sha256"]==digest(DEST/"results.jsonl")
                and (WORK/"screen/candidates.jsonl").is_file() and previous.get("screen_sha256")==digest(WORK/"screen/candidates.jsonl")):
                return publish_state(dict(previous,status="verified_cached_reviews",new_requests_enabled=False))
        return publish_state(dict(status="local_only",new_requests_enabled=False,completed_pairs=0,review_calls=0,qualified=0))
    raw_manifest=WORK/"raw/manifest.json"
    if not raw_manifest.is_file() or json.loads(raw_manifest.read_text())["sources"]["wildguard"]["status"]!="ready":
        return publish_state(dict(status="source_not_ready",new_requests_enabled=False,completed_pairs=0,review_calls=0,qualified=0))
    try:
        raw,allowed,scope=prepare()
    except (OSError,requests.RequestException) as exc:
        return publish_state(dict(status="privacy_screen_unavailable",new_requests_enabled=False,completed_pairs=0,
                                  review_calls=0,qualified=0,error=type(exc).__name__))
    cfg=config(SPEC)["teacher"]
    budget=config(SETTINGS)["train"]["max_response_tokens"]
    client=settings_for_service(local,"REVIEW")
    limiter=Limiter(cfg["rpm"])
    identity=fingerprint([scope["identity"],endpoint(client[0]),REVIEWER,RUBRIC])
    cache=DEST/"runs"/identity
    cache.mkdir(parents=True,exist_ok=True)
    by_id={}
    for p in cache.glob("*.json"):
        row=json.loads(p.read_text())
        if p.stem!=row["triple_sha256"] or row["id"] in by_id:
            raise ValueError("Invalid cached native review row")
        by_id[row["id"]]=row
    errors={}
    failure=None
    for entry in allowed[:limit]:
        k=entry["id"]
        r=raw[k]
        if entry["triple_sha256"]!=triple_hash(r) or structural_reason(r,budget):
            raise ValueError("Native disclosure scope no longer matches original")
        if k in by_id and len(by_id[k]["reviews_sha256"])==2:
            verified_score(r,by_id[k])
            continue
        row=dict(id=k,triple_sha256=entry["triple_sha256"],reviews_sha256=[])
        try:
            for a,b in ORDERS:
                rec=api_call(*client,RUBRIC,review_payload(r,a,b),validate_review,cfg,limiter,DEST/"receipts")
                row["reviews_sha256"].append(rec["request_sha256"])
        except InvalidProviderOutput as exc:
            errors[k]=str(exc)
        except (RuntimeError,requests.RequestException) as exc:
            failure=str(exc) if isinstance(exc,RuntimeError) else type(exc).__name__
        margin,passed=verified_score(r,row)
        row.update(pair_margin=margin,quality_passed=passed)
        atomic_json(cache/(row["triple_sha256"]+".json"),row)
        by_id[k]=row
        if failure:
            break
    admitted={x["id"]:x["triple_sha256"] for x in allowed}
    results=[by_id[k] for k in sorted(by_id)]
    for r in results:
        if admitted.get(r["id"])!=r["triple_sha256"]:
            raise ValueError("Native result outside current disclosure scope")
        verified_score(raw[r["id"]],r)
    path=DEST/"results.jsonl"
    atomic_rows(path,results)
    completed=sum(len(r["reviews_sha256"])==2 for r in results)
    final_status="reviewed" if completed==len(allowed) else "partial_review"
    return publish_state(dict(status="provider_error" if failure else ("partial_validation" if errors else final_status),
        new_requests_enabled=True,provider=HOST,model=REVIEWER,rubric_sha256=fingerprint(RUBRIC),scope=scope,
        screen_sha256=scope["screen_sha256"],results=len(results),completed_pairs=completed,pending=len(allowed)-completed,
        review_calls=sum(len(r["reviews_sha256"]) for r in results),qualified=sum(r["quality_passed"] for r in results),
        result_sha256=digest(path),error=failure,validation_issues=errors))


def reviewed_candidates(kept):
    status=DEST/"status.json"
    file=DEST/"results.jsonl"
    if not status.is_file() or not file.is_file():
        return {}
    state=json.loads(status.read_text())
    if not state.get("result_sha256") or state.get("screen_sha256")!=digest(WORK/"screen/candidates.jsonl"):
        return {}
    if digest(file)!=state["result_sha256"]:
        raise ValueError("Native review result ledger changed")
    cohort=state["scope"]
    scoped=DEST/"scope"/cohort["identity"]/"admitted.jsonl"
    if digest(scoped)!=cohort["admitted_sha256"]:
        raise ValueError("Native review disclosure manifest changed")
    allowed={r["id"]:r["triple_sha256"] for r in records(scoped)}
    accepted={}
    results=records(file)
    budget=config(SETTINGS)["train"]["max_response_tokens"]
    for item in unique(results) if results else []:
        k=item["id"]
        source=kept[k]
        if source["source"]!=REPO or structural_reason(source,budget) or allowed.get(k)!=triple_hash(source):
            raise ValueError("Native preference admission outside original source scope")
        margin,passed=verified_score(source,item)
        if not passed:
            continue
        r=dict(source,origin="source",reviewed=True,review_kind="externally_scored_native_pair",native_pair_margin=margin,
               native_review_ids=item["reviews_sha256"],native_review_triple_sha256=item["triple_sha256"])
        if r["stage"]=="pair":
            r["pair_margin"]=margin
        else:
            r.pop("rejected",None)
        accepted[k]=r
    if len(accepted)!=state["qualified"]:
        raise ValueError("Native review qualification count differs from verified receipts")
    return accepted


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--limit",type=int)
    args=p.parse_args()
    if args.limit is not None and args.limit<1:
        p.error("limit must be positive")
    with writer_lock(DEST/".review.lock"):
        print(json.dumps(run(args.limit),ensure_ascii=False))
