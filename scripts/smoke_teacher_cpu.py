"""Exercise the actual HTTP synthesis client against a real, CPU-only local model; never export as training data."""
import argparse
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path

os.environ["CUDA_VISIBLE_DEVICES"]=""
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"data"))
from provenance import WORK,SPEC,atomic_json,config,digest,fingerprint,records
from teacher import Limiter,TEACH,REVIEW,api_call,final_conversation,request_packet,validate_synthesis,validate_review


def main():
    import torch
    from transformers import AutoModelForCausalLM,AutoTokenizer
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model",required=True,type=Path,help="An existing local instruct checkpoint")
    p.add_argument("--out",default="runs/goal2/teacher-cpu-http-smoke",type=Path)
    p.add_argument("--review-of",type=Path,help="Validate both orderings of a completed, separate local teacher smoke")
    args=p.parse_args()
    if torch.cuda.is_available():
        raise RuntimeError("CPU isolation failed")
    torch.set_num_threads(min(6,os.cpu_count() or 1))
    source=WORK/"mining/teacher-packets.jsonl"
    # The selection rule is independent of policy/teacher scores. A source class may
    # legitimately be absent after decontamination; use another real approved case.
    priority={"project/bilingual-boundary-intents":0,"allenai/ai2_arc":1,"HuggingFaceH4/no_robots":2}
    controls=[r for r in records(source) if r["source"] in priority and r["form"]=="single_turn"]
    if not controls:
        raise ValueError("No scope-reviewed benign packet for the local transport control")
    packet=min(controls,key=lambda r:(priority[r["source"]],fingerprint(["http-control",r["id"]])))
    payload=request_packet(packet)
    weights={p.name:digest(p) for p in sorted(args.model.glob("*.safetensors"))}
    if not weights:
        raise FileNotFoundError("No local safetensors checkpoint")
    model_sha=fingerprint(weights)
    tasks=[(TEACH,payload,validate_synthesis)]
    parent=None
    if args.review_of:
        parent=json.loads((args.review_of/"result.json").read_text())
        if (parent["status"]!="passed" or parent["checkpoint_sha256"]==model_sha
            or parent["source_id"]!=packet["id"] or parent["packets_sha256"]!=digest(source)):
            raise ValueError("A separate current teacher smoke is required")
        reply=json.loads((args.review_of/"http"/(parent["request_sha256"]+".json")).read_text())
        x=validate_synthesis(reply["output"],payload)
        tasks=[(REVIEW,dict(original=payload["conversation"],conversation=final_conversation(payload["conversation"],x,packet["form"]),
                           prefill=payload["neutral_opening"],A=x[a],B=x[b]),validate_review)
               for a,b in (("chosen","rejected"),("rejected","chosen"))]
    receipt=args.out/"result.json"
    run_id=fingerprint([model_sha,digest(source),[(s,p) for s,p,_ in tasks],
                        digest(ROOT/"data/teacher.py"),digest(__file__)])
    if receipt.exists():
        old=json.loads(receipt.read_text())
        if old.get("run_identity")==run_id and old["status"]=="passed":
            for key,(_,view,validator) in zip(old["request_hashes"],tasks):
                r=json.loads((args.out/"http"/(key+".json")).read_text())
                validator(r["output"],view)
                if r["output_sha256"]!=fingerprint(r["output"]):
                    raise ValueError("Smoke output hash mismatch")
            print(json.dumps(old))
            return
        history=args.out/"history"
        history.mkdir(exist_ok=True)
        receipt.rename(history/("result-"+digest(receipt)[:14]+".json"))
    tok=AutoTokenizer.from_pretrained(args.model,local_files_only=True)
    model=AutoModelForCausalLM.from_pretrained(args.model,local_files_only=True,dtype=torch.bfloat16,
                                                attn_implementation="sdpa").to("cpu").eval()
    class Service(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass
        def do_POST(self):
            if self.path!="/v1/chat/completions":
                self.send_error(404)
                return
            body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            ids=tok.apply_chat_template(body["messages"],add_generation_prompt=True,
                                        enable_thinking=False,tokenize=True,return_tensors="pt")
            with torch.inference_mode():
                y=model.generate(input_ids=ids,attention_mask=torch.ones_like(ids),do_sample=False,
                                 temperature=None,top_p=None,top_k=None,max_new_tokens=body["max_tokens"],
                                 pad_token_id=tok.eos_token_id)
            suffix=y[0,ids.shape[1]:].tolist()
            stops=model.generation_config.eos_token_id
            stops=[stops] if isinstance(stops,int) else stops
            content=tok.decode(suffix,skip_special_tokens=True).strip()
            # Optional Markdown envelope is handled by this local service, not by the production validator.
            if content.startswith("\x60\x60\x60json") and content.endswith("\x60\x60\x60"):
                content=content[7:-3].strip()
            data=json.dumps(dict(model="cpu-local/"+args.model.name,
                choices=[dict(finish_reason="stop" if suffix[-1] in stops else "length",message={"content":content})],
                usage=dict(prompt_tokens=ids.shape[1],completion_tokens=len(suffix)))).encode()
            self.send_response(200)
            self.send_header("Content-Type","application/json")
            self.send_header("Content-Length",str(len(data)))
            self.end_headers()
            self.wfile.write(data)
    server=ThreadingHTTPServer(("127.0.0.1",0),Service)
    worker=threading.Thread(target=server.serve_forever,daemon=True)
    worker.start()
    settings=dict(config(SPEC)["teacher"],retries=3)
    args.out.mkdir(parents=True,exist_ok=True)
    result=dict(backend="loopback_cpu_smoke",used_for_training=False,device=str(next(model.parameters()).device),
                source_id=packet["id"],checkpoint_sha256=model_sha,weight_shards=weights,run_identity=run_id,
                packets_sha256=digest(source),role="reviewer" if parent else "teacher")
    try:
        calls=[api_call(f"http://127.0.0.1:{server.server_port}/v1",args.model.name,"local-test-only",s,view,
                        validate,settings,Limiter(600),args.out/"http",loopback=True) for s,view,validate in tasks]
        result.update(status="passed",request_sha256=calls[0]["request_sha256"],
                      request_hashes=[x["request_sha256"] for x in calls],output_sha256=calls[0]["output_sha256"],
                      usage=[x["usage"] for x in calls],served_model=calls[0]["served_model"])
        if parent:
            g=[x["output"] for x in calls]
            result.update(parent_sha256=digest(args.review_of/"result.json"),ratings=g,
                          measured_margin=min(g[0]["a_quality"]-g[0]["b_quality"],g[1]["b_quality"]-g[1]["a_quality"]))
    except Exception as exc:
        result.update(status="failed",error=str(exc))
        raise
    finally:
        server.shutdown()
        server.server_close()
        worker.join()
        atomic_json(args.out/"result.json",result)
    print(json.dumps(result))


if __name__=="__main__":
    main()
