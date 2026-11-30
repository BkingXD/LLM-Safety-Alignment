"""Download public, revision-pinned judge artifacts and verify their publisher hashes."""
import concurrent.futures
import hashlib
import json
import os
import shutil
import time
import urllib.request
from pathlib import Path

from common import config, digest, write_json
from run_io import writer_lock

PINNED_RECEIPTS={
    "d1a3e8f13f8c3566299d95fcfc9a8d2382a9affc":"bd8e9982c00fd63f297526fbbc18481b4d01c03a7df732011694b3c376094421",
    "614241f622f53c4eeff9890bdc4f31cfecc418b3":"03ec1aec8d45c4660feb7b5f1b22051c2f6b575dddf73f25635ccc740efec552",
    "fada3b2f655b89601929198343c94cd2f64d93cc":"e392de0dd17a6ee060f64bb2216fe955c9571c6528cebe847e1edfb0ee0c095b",
    "8d60280075beb3d5dc3b416cfed14dea53dec2bb":"7c9727d7fd9253846d6ba25eb1478a4047dc7ec5d912a8676d811b3aface0c05",
}


def verified_local(path,rev):
    receipt=path/"verified.json"
    if not receipt.exists() or digest(receipt)!=PINNED_RECEIPTS.get(rev):
        return False
    for name,expected in json.loads(receipt.read_text())["publisher_hashes"].items():
        file=path/name
        if not file.is_file():
            return False
        if len(expected)==64:
            actual=digest(file)
        else:
            h=hashlib.sha1(f"blob {file.stat().st_size}\0".encode())
            h.update(file.read_bytes())
            actual=h.hexdigest()
        if actual!=expected:
            return False
    return True


def download(url, dest, size, start=0, end=None):
    for attempt in range(4):
        try:
            headers = {"Range":f"bytes={start}-{end-1}"} if end is not None else {}
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req,timeout=90) as response, dest.open("wb") as f:
                if end is not None and not response.headers.get("Content-Range","").startswith(f"bytes {start}-{end-1}/"):
                    raise ValueError("Wrong download range")
                shutil.copyfileobj(response,f,1<<20)
            if dest.stat().st_size != size:
                raise ValueError("Incomplete download")
            return
        except (OSError,ValueError):
            if attempt==3:
                raise
            time.sleep(2**attempt)


def get_model(spec):
    repo, rev, path = spec["repo"], spec["revision"], Path(spec["path"])
    path.mkdir(parents=True, exist_ok=True)
    if verified_local(path,rev):
        print(repo,rev,"verified offline",flush=True)
        return
    with urllib.request.urlopen(f"https://huggingface.co/api/models/{repo}/revision/{rev}?blobs=true",timeout=30) as r:
        meta = json.load(r)
    if meta["sha"]!=rev or meta.get("gated"):
        raise ValueError("Expected an ungated, pinned snapshot")
    hashes = {}
    for f in meta["siblings"]:
        name,n = f["rfilename"], f["size"]
        if "/" in name or not (name.endswith((".json",".txt",".safetensors",".jinja",".bpe.model")) or name in {"LICENSE","README.md"}):
            continue
        final = path/name
        expected = f["lfs"]["sha256"] if "lfs" in f else f["blobId"]
        def checksum(file):
            h = hashlib.sha256() if "lfs" in f else hashlib.sha1(f"blob {n}\0".encode())
            with file.open("rb") as src:
                for b in iter(lambda:src.read(1<<20), b""):
                    h.update(b)
            return h.hexdigest()
        hashes[name] = expected
        if final.exists() and final.stat().st_size==n and checksum(final)==expected:
            continue
        url=f"https://huggingface.co/{repo}/resolve/{rev}/{name}"
        tmp = final.with_suffix(final.suffix+".incomplete")
        if n < 32<<20:
            download(url,tmp,n)
        else:
            pieces = []
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                jobs=[]
                for a in range(0,n,32<<20):
                    b=min(n,a+(32<<20))
                    part=path/f".{name}.{a}.part"
                    pieces.append(part)
                    if not part.exists() or part.stat().st_size!=b-a:
                        jobs.append(pool.submit(download,url+f"?start={a}&end={b-1}",part,b-a,a,b))
                for job in jobs:
                    job.result()
            with tmp.open("wb") as out:
                for part in pieces:
                    with part.open("rb") as src:
                        shutil.copyfileobj(src,out,1<<20)
        if checksum(tmp)!=expected:
            for part in path.glob(f".{name}.*.part"):
                part.unlink()
            raise ValueError(f"{name}: publisher checksum failed")
        os.replace(tmp,final)
        for part in path.glob(f".{name}.*.part"):
            part.unlink()
    write_json(path/"verified.json",dict(repo=repo, revision=rev, publisher_hashes=hashes))
    print(repo,rev,"verified",flush=True)


if __name__=="__main__":
    specs=config("configs/judges.yaml")
    with writer_lock(".cache/judge-download.lock"):
        for name in ("safety","refusal"):
            get_model(specs[name])
