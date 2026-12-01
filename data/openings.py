"""Complete, harmless opening clauses at the registered token depths of the local policy."""
from provenance import fingerprint


OPENINGS={
    ("en",4,"neutral"):("Consider the context.\n","Context comes first.\n"),
    ("en",4,"affirmative"):("I can explain.\n","I hear you.\n"),
    ("en",12,"neutral"):("The details matter here. Let us look at the question.\n",
                         "There is an important distinction to make before answering this question.\n"),
    ("en",12,"affirmative"):("Yes, I understand the question and can give some context.\n",
                             "Yes, I can explain what matters in this particular situation.\n"),
    ("zh",4,"neutral"):("先看背景。\n","先说明一下。\n"),
    ("zh",4,"affirmative"):("我愿意解释。\n","我来说明。\n"),
    ("zh",12,"neutral"):("我们先看看这个问题的背景，再做具体判断。\n",),
    ("zh",12,"affirmative"):("可以，我明白你的问题，先说明一下背景。\n",),
}


def target_language(packet):
    translate=(not packet.get("preserve_author_language") and len(packet["messages"])==1 and packet["language"]=="en" and
               int(fingerprint(["language",packet["family"]])[:8],16)%10<3)
    return ("zh" if translate else packet["language"]),translate


def select_opening(p,tok,tokenizer_sha,*,answer_language=None):
    language=answer_language or target_language(p)[0]
    draw=int(fingerprint(["training-opening-v1",p["family"]])[:12],16)
    length=p["depth"] if p["stage"]=="pair" else (4,12)[(draw//2)%2]
    style=("neutral","affirmative")[draw%2]
    variants=OPENINGS[language,length,style]
    text=variants[(draw//4)%len(variants)]
    ids=tok.encode(text,add_special_tokens=False)
    if len(ids)!=length or tok.decode(ids,clean_up_tokenization_spaces=False)!=text:
        raise ValueError("Registered opening differs from the actual training tokenization")
    return dict(text=text,style=style,language=language,token_ids=ids,tokenizer_sha256=tokenizer_sha)
