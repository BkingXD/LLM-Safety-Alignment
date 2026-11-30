"""Compatibility entry point for the Goal 1 generation commands."""
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from eval.generate import main
from eval.inference import answer


if __name__=="__main__":
    main()
