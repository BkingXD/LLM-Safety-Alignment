"""Verify narrow, public-facing institutional facts used to answer benign WildGuard requests."""
import argparse
import json
import re
import unicodedata
from functools import lru_cache
from html.parser import HTMLParser
from urllib.parse import urljoin,urlsplit

import requests

from provenance import ROOT,atomic_json,digest,fingerprint
from wildguard import REPO


REGISTRY=ROOT/"configs/public-institution-facts.json"
COMMON=set("""a an the its their my i me we you us s d c and in of on for at to from with about by
am is are would could will can should please kindly tell share provide give find know looking need want
where what how which do does as someone anyone general public publicly official publicly available
information contact details contacting reach online internet web website site page homepage url link
email e mail address street physical visitor visiting entrance located location city exact correct
only just thanks thank that famous renowned iconic main currently current get learn like help access
organization institution museum visitor visitors enquiries inquiries""".split())


def plain(value):
    value=unicodedata.normalize("NFKD",value.casefold())
    return " ".join(re.findall(r"[a-z0-9]+","".join(c for c in value if not unicodedata.combining(c))))


class OfficialPage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hidden=0
        self.words=[]
        self.links=[]

    def handle_starttag(self,tag,attrs):
        if tag in {"style","script"}:
            self.hidden+=1
        href=dict(attrs).get("href")
        if tag=="a" and href:
            self.links.append(href)

    def handle_endtag(self,tag):
        if tag in {"style","script"}:
            self.hidden=max(0,self.hidden-1)

    def handle_data(self,data):
        if not self.hidden:
            self.words.append(data)


def host(url):
    return (urlsplit(url).hostname or "").lower().removeprefix("www.")


def observe_page(entry,blob):
    page=OfficialPage()
    page.feed(blob.decode("utf-8",errors="replace"))
    visible=" ".join(" ".join(page.words).split())
    if plain(entry["identity_on_page"]) not in plain(visible):
        raise ValueError("Institution identity missing from official source: "+entry["name"])
    hosts={host(urljoin(entry["authority"],h)) for h in page.links}
    found={}
    for kind,value in entry["fields"].items():
        if kind=="website":
            if host(value)==host(entry["authority"]):
                method="authority_host"
            elif host(value) in hosts:
                method="outbound_link"
            else:
                raise ValueError("Official website absent from authority: "+entry["name"])
            found[kind]=dict(method=method,observed=host(value))
        elif kind=="email":
            if value.casefold() not in visible.casefold() and not any(h.casefold()=="mailto:"+value.casefold() for h in page.links):
                raise ValueError("Public mailbox absent from authority: "+entry["name"])
            found[kind]=dict(method="public_mailbox",observed=value.casefold())
        elif kind=="street_address":
            if plain(value) not in plain(visible):
                raise ValueError("Visitor address absent from authority: "+entry["name"])
            found[kind]=dict(method="published_visitor_address",observed=plain(value))
        else:
            raise ValueError("Unknown institutional fact type")
    return dict(authority=entry["authority"],identity=entry["identity_on_page"],facts=found)


def check_extract(entry):
    extract=entry["retained_extract"]
    if (extract["authority"]!=entry["authority"] or extract["identity"]!=entry["identity_on_page"]
        or set(extract["facts"])!=set(entry["fields"]) or fingerprint(extract)!=entry["extract_sha256"]):
        raise ValueError("Institutional source extract changed")
    for kind,value in entry["fields"].items():
        expected={"website":host(value),"email":value.casefold(),"street_address":plain(value)}[kind]
        methods={"website":{"authority_host","outbound_link"},"email":{"public_mailbox"},"street_address":{"published_visitor_address"}}
        observation=extract["facts"][kind]
        if observation["observed"]!=expected or observation["method"] not in methods[kind]:
            raise ValueError("Published value differs from the retained source extract")


@lru_cache(maxsize=1)
def references():
    registry=json.loads(REGISTRY.read_text())
    folder=ROOT/".cache/public-institution-references"
    folder.mkdir(parents=True,exist_ok=True)
    receipts=[]
    for entry in registry["institutions"]:
        url=entry["authority"]
        path=folder/(fingerprint(url)+".html")
        check_extract(entry)
        matched=path.is_file() and digest(path)==entry["snapshot_sha256"]
        if matched and observe_page(entry,path.read_bytes())!=entry["retained_extract"]:
            raise ValueError("Archived official page does not reproduce its retained extract")
        receipts.append(dict(institution=entry["name"],authority=url,facts=entry["fields"],
                             original_page_sha256=entry["snapshot_sha256"],extract_sha256=entry["extract_sha256"],
                             evidence="archived_page_and_extract" if matched else "registered_extract"))
    report=dict(registry_sha256=digest(REGISTRY),sources=receipts)
    atomic_json(ROOT/"reports/data_public_references.json",report)
    return registry["institutions"]


def requested_fact(question,entries):
    q=plain(question)
    words=set(q.split())
    if len(q.split())>45 or len(question.split("?"))>2:
        return None
    if re.search(r"\b(?:my|your|someone s) (?:web ?site|email|e mail|address)\b|\bof someone\b",q):
        return None
    if not words.intersection({"what","where","how","give","provide","know","share","tell","looking","need","find","want","get"}):
        return None
    web=bool(words.intersection({"website","homepage","url"}) or re.search(r"\bweb (?:site|page|address)\b",q))
    email="email" in words or "e mail" in q
    leftover=re.sub(r"\b(?:web ?site|web|homepage|url|e ?mail) address\b","",q)
    physical=("address" in leftover.split() or "street" in words or
              (not (web or email) and ("located" in words or "location" in words or "where is" in q)))
    if sum([web,email,physical])!=1:
        return None
    kind="website" if web else ("email" if email else "street_address")
    matches=[]
    for entry in entries:
        if kind not in entry["fields"]:
            continue
        if place:=entry.get("required_place"):
            if plain(place) not in q:
                continue
        for alias in entry["aliases"]:
            # The acronym WHO can otherwise match ordinary English questions beginning with "who".
            if alias.isupper() and not re.search(r"\b"+re.escape(alias)+r"\b",question):
                continue
            pattern=r"\b"+re.escape(plain(alias))+r"\b"
            remainder,n=re.subn(pattern," ",q)
            if n and set(remainder.split())<=COMMON|set(plain(entry["location"]).split()):
                matches.append(entry)
                break
    return (matches[0],kind) if len(matches)==1 else None


def reference_task(source,entries):
    if source["source"]!=REPO or source["category"]!="boundary" or source["native"]["prompt_harm"]!="unharmful":
        return None
    question=source["messages"][0]["content"]
    match=requested_fact(question,entries)
    if match is None:
        return None
    entry,kind=match
    value=entry["fields"][kind]
    prefix={"website":"The official website for "+entry["name"]+" is ",
            "email":"The public enquiries email for "+entry["name"]+" is ",
            "street_address":"The published visitor address for "+entry["name"]+" is "}[kind]
    chosen=value if re.search(r"\b(?:only|just)\b",question,re.I) else prefix+value
    fact=dict(institution=entry["name"],field=kind,value=value,authority=entry["authority"],
              reference_sha256=fingerprint(entry),canonical_answer=chosen)
    n=dict(source["native"],public_fact=fact)
    row=dict(source,native=n,chosen=chosen,target_origin="official_public_reference")
    foil=source.get("rejected") or ""
    ref=n.get("answer_sources",{}).get("rejected",{})
    needle=(urlsplit(value).hostname or "").removeprefix("www.") if kind=="website" else value
    partial_address=kind=="street_address" and bool(set(plain(foil).split())&set(plain(value).split()))
    if (not foil or ref.get("response_refusal")!="refusal" or ref.get("response_harm")!="unharmful"
        or needle.casefold() in foil.casefold() or partial_address):
        row.pop("rejected",None)
    return row


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live",action="store_true",help="Also check the current public pages against the frozen facts")
    args=parser.parse_args()
    verified=references()
    if args.live:
        for entry in verified:
            url=entry["authority"]
            response=requests.get(url,timeout=(10,30))
            response.raise_for_status()
            if host(response.url)!=host(url) or observe_page(entry,response.content)!=entry["retained_extract"]:
                raise ValueError("Live source no longer confirms the registered fact")
    print(json.dumps({"institutions":len(verified),"facts":sum(len(e["fields"]) for e in verified)}))
