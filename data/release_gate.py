"""Re-audit source/teacher evidence, issue the native release if complete, and write the data report."""
import argparse
import json
from finalize import finish,markdown
from provenance import WORK,writer_lock

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--heldout",nargs="*",default=[])
    a=p.parse_args()
    with writer_lock(WORK/".finalize.lock"):
        state,sample=finish(a.heldout)
        markdown(state,sample)
    print(json.dumps({k:state[k] for k in ("status","raw_rows","screened","provisional_selected","blockers")}))
