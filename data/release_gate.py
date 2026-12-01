"""Re-audit source/teacher evidence, issue the native release if complete, and write the data report."""
import argparse
import json
from pathlib import Path
from finalize import finish,markdown
from provenance import ROOT,WORK,writer_lock

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--heldout",nargs="*",default=[])
    p.add_argument("--reference-out",type=Path,help="Reconstruct the frozen candidate reference pool under runs/ for a prospective audit")
    a=p.parse_args()
    with writer_lock(WORK/".finalize.lock"):
        if a.reference_out:
            target=a.reference_out.resolve()
            if not target.is_relative_to(ROOT/"runs"):
                p.error("--reference-out must be a local runs/ directory")
            output=finish(a.heldout,reference_out=target)
        else:
            state,sample=finish(a.heldout)
            markdown(state,sample)
            output={k:state[k] for k in ("status","raw_rows","screened","provisional_selected","blockers")}
    print(json.dumps(output))
