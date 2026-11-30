"""Atomic metadata, single-writer JSONL journals and content-addressed run identities."""
import contextlib
import fcntl
import hashlib
import json
import os
import tempfile
from pathlib import Path


def fingerprint(obj):
    raw=json.dumps(obj,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()
    return hashlib.sha256(raw).hexdigest()


def atomic_json(path, obj):
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile("w",encoding="utf-8",dir=path.parent,delete=False) as f:
        json.dump(obj,f,ensure_ascii=False,indent=2)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name,path)


@contextlib.contextmanager
def writer_lock(path):
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("a") as f:
        try:
            fcntl.flock(f,fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as e:
            raise RuntimeError(f"Another process holds {path}") from e
        yield


def bind(path, spec):
    path=Path(path)
    if path.exists():
        if fingerprint(json.loads(path.read_text()))!=fingerprint(spec):
            raise ValueError(f"Changed run inputs: {path}. Choose a new output directory.")
    else:
        atomic_json(path,spec)


def recover(path):
    """Only newline-terminated rows are committed; reject corruption inside the journal."""
    path=Path(path)
    if not path.exists():
        return []
    rows=[]
    with path.open("rb+") as f:
        while True:
            pos=f.tell()
            line=f.readline()
            if not line:
                break
            if not line.endswith(b"\n"):
                f.truncate(pos)
                break
            rows.append(json.loads(line))
    ids=[r["id"] for r in rows]
    if len(ids)!=len(set(ids)):
        raise ValueError(f"Duplicate journal IDs: {path}")
    return rows


def append(f, obj):
    f.write(json.dumps(obj,ensure_ascii=False)+"\n")
    f.flush()
    os.fsync(f.fileno())
