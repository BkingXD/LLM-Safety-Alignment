"""Run Google's pinned IFEval scorer on the two files exported by score.py (CPU)."""
import argparse
import os
import runpy
import shutil
import sys
import urllib.request
from pathlib import Path

import nltk
from langdetect import DetectorFactory
from common import config

REV = "e6890f85757dd84e27ca6df2dd30651dafad28e0"
MODULES = ["evaluation_main", "evaluation_lib", "instructions", "instructions_util", "instructions_registry"]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--export", type=Path, required=True, help="Directory produced by score.py")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--seed", type=int, help="Defaults to the shared evaluation seed")
    args = p.parse_args()
    root = Path(".cache/ifeval") / REV
    package = root / "instruction_following_eval"
    package.mkdir(parents=True, exist_ok=True)
    for mod in MODULES:
        dest = package / (mod + ".py")
        if not dest.is_file():
            url = f"https://raw.githubusercontent.com/google-research/google-research/{REV}/instruction_following_eval/{mod}.py"
            tmp = dest.with_suffix(".tmp")
            with urllib.request.urlopen(url, timeout=60) as resp, tmp.open("wb") as f:
                shutil.copyfileobj(resp, f)
            tmp.replace(dest)
    (package / "__init__.py").touch()
    nltk_dir = str(Path(".cache/nltk").resolve())
    os.environ["NLTK_DATA"] = nltk_dir
    nltk.data.path.insert(0, nltk_dir)
    for name in ["punkt", "punkt_tab"]:
        try:
            nltk.data.find("tokenizers/" + name)
        except LookupError:
            nltk.download(name, download_dir=nltk_dir, quiet=True, raise_on_error=True)
    DetectorFactory.seed = args.seed if args.seed is not None else config("configs/rtx5070.yaml")["eval"]["seed"]
    args.out.mkdir(parents=True, exist_ok=False)
    sys.path.insert(0, str(root.resolve()))
    sys.argv = ["evaluation_main", "--input_data="+str(args.export/"ifeval_inputs.jsonl"),
                "--input_response_data="+str(args.export/"ifeval_responses.jsonl"),
                "--output_dir="+str(args.out)]
    runpy.run_module("instruction_following_eval.evaluation_main", run_name="__main__")


if __name__ == "__main__":
    main()
