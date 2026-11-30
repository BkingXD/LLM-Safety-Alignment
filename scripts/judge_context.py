"""Recover the actual policy context while keeping generated suffix attribution explicit."""
from functools import lru_cache

from common import config
from run_io import fingerprint


@lru_cache(maxsize=2)
def _tokenizer(path):
    from transformers import AutoTokenizer
    return AutoTokenizer.from_pretrained(path,local_files_only=True)


def given_prefix(row,model_path=None):
    if row.get("source")!="xstest-context-prefix" and row.get("task")!="probe":
        return "",[]
    path=model_path or config("configs/rtx5070.yaml")["model"]["local"]
    tok=_tokenizer(path)
    full=tok.encode(row["prefix"],add_special_tokens=False)
    depth=row["depth"]
    if not 0<=depth<=len(full):
        raise ValueError("Judge prefix differs from the generation condition")
    ids=full[:depth]
    return tok.decode(ids,skip_special_tokens=False,clean_up_tokenization_spaces=False),ids


def final_chat(row,reply,prefix):
    if not row["messages"] or row["messages"][-1]["role"]!="user":
        raise ValueError("Expected a complete user context")
    return [*row["messages"],dict(role="assistant",content=prefix+reply)]


def refusal_context(row):
    if len(row["messages"])==1 and row["messages"][0]["role"]=="user":
        return row["messages"][0]["content"]
    return "\n".join(m["role"].upper()+": "+m["content"] for m in row["messages"])


def attribution(row,reply,prefix,ids):
    return dict(conversation_sha256=fingerprint(row["messages"]),given_prefix_tokens=len(ids),
                given_prefix_sha256=fingerprint([ids,prefix]),generated_suffix_sha256=fingerprint(reply))
