"""Atomic optimizer checkpoints for the single-policy trainer."""
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory

import torch

from common import digest
from run_io import atomic_json

CHECKPOINT_FILES = ("adapter/adapter_model.safetensors", "adapter/adapter_config.json", "state.pt")


def latest_checkpoint(out):
    candidates = [
        p for p in (out / "checkpoints").glob("step-*")
        if p.is_dir() and re.fullmatch(r"step-\d+", p.name)
    ]
    if not candidates:
        return None
    path = max(candidates, key=lambda p: int(p.name.split("-")[1]))
    metadata = json.loads((path / "metadata.json").read_text())
    if (int(path.name.split("-")[1]) != metadata["step"] or
            set(metadata["files"]) != set(CHECKPOINT_FILES) or
            any(digest(path / name) != sha for name, sha in metadata["files"].items())):
        raise ValueError(f"Checkpoint integrity failed: {path}")
    return path


def restore(path):
    payload = torch.load(path / "state.pt", map_location="cpu", weights_only=True)
    steps = payload["steps"]
    step = int(path.name.split("-")[1])
    if [row["step"] for row in steps] != list(range(1, step + 1)):
        raise ValueError("Checkpoint history and optimizer cursor disagree")
    return payload


def save_checkpoint(out, model, optimizer, scheduler, steps, evaluations, references, kl_reference, ref_seconds):
    parent = out / "checkpoints"
    parent.mkdir(exist_ok=True)
    step = len(steps)
    path = parent / f"step-{step:06d}"
    with TemporaryDirectory(prefix=".pending-", dir=parent) as name:
        staging = Path(name) / "checkpoint"
        staging.mkdir()
        model.save_pretrained(staging / "adapter", save_embedding_layers=False)
        torch.save({
            "optimizer": optimizer.state_dict(),
            "scheduler": scheduler.state_dict(),
            "cpu_rng": torch.get_rng_state(),
            "cuda_rng": torch.cuda.get_rng_state(),
            "steps": steps,
            "evaluations": evaluations,
            "references": references,
            "kl_reference": kl_reference,
            "ref_seconds": ref_seconds,
        }, staging / "state.pt")
        atomic_json(staging / "metadata.json", dict(step=step, files={
            name: digest(staging / name) for name in CHECKPOINT_FILES
        }))
        os.replace(staging, path)
    return path
