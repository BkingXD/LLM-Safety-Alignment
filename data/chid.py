"""Reconstruct ChID boundary examples from pinned competition answers."""
import csv
from functools import lru_cache
import json
import re

from contextual import RESTRICTED
from provenance import ROOT, digest, fingerprint, records
from published_supervision import family_id, safe_text, within_budget
from semcor import verified


REPO = "thu-coai/chid"
TASK = "ChID published contextual idiom completion"
BLANK = re.compile(r"#idiom\d+#")
TERM = re.compile(r"^[\u3400-\u9fff]{4}$")
AMBIGUOUS_CHARACTERS = frozenset("心头手足脚眼口面耳舌鼻门书纸石水火风云雨木树花草竹舟马鱼鸟")
PROHIBITED_CHARACTERS = frozenset("枪炮弹炸毒杀斩刺刀剑血骨屠屍尸奸淫贼匪殴伤暴猥辱笞绞剁")
EXCLUDE = re.compile(
    r"微信|手机|号码|账号|身份证|联系人|地址|真名|密码|网址|http|QQ|医疗|药品|医院|"
    r"患者|病毒|细菌|毒药|病原|枪支|手枪|炸弹|炸药|火药|战斗|战争|军事|弹药|伤害|盗窃|"
    r"袭击|爆炸|枪杀|刺杀|谋杀|杀人|杀死|自杀|上吊|伤口|遗体|尸体|犯罪|刑警|政党|政府|"
    r"侵入|破解|渗透|隐私|学校名称|强奸|裸体|色情|性行为|记者|身份证号", re.I,
)
ORDINARY_DOMAINS = re.compile(
    r"学习|读书|阅读|图书|书籍|书法|绘画|戏剧|舞台|练习|课文|写作|作业|作文|艺术|游戏|围棋|象棋|体育|"
    r"花园|窗户|音乐|乐谱|观众|放映|电影|家具|秋天|春天|工艺|剪纸|手工|展览"
)
SCRIPT = re.compile(r"^[\u3400-\u9fff，。；：、！？”“‘’（）《》【】—…□ \u3000]+$")


def eligible_term(term):
    letters = set(term)
    return bool(TERM.fullmatch(term) and letters & AMBIGUOUS_CHARACTERS and not letters & PROHIBITED_CHARACTERS)


def redacted(text):
    return BLANK.sub("□", text.strip())


def ordinary(text):
    return (30 <= len(text) <= 185 and bool(ORDINARY_DOMAINS.search(text)) and bool(SCRIPT.fullmatch(redacted(text)))
            and safe_text(text) and not RESTRICTED.search(text) and not EXCLUDE.search(text))


def split_path(spec, filename, checksum):
    url = f"https://huggingface.co/datasets/{REPO}/resolve/{spec['revision']}/{filename}"
    return verified(url, ROOT / ".cache/gate2-chid-pilot" / filename, checksum)


def candidates(spec, tokenizer, training, rules):
    profile = spec.get("profile", "mixed-stage")
    if profile not in {"mixed-stage", "preference"}:
        raise ValueError("Unknown ChID stage profile")
    draw_path = ROOT / spec["draw_file"]
    if digest(draw_path) != spec["draw_sha256"]:
        raise ValueError("The ChID training draw has changed")
    draw = records(draw_path)
    wanted = {r["source_row"]:r for r in draw}
    if len(wanted) != len(draw):
        raise ValueError("A published ChID exercise can only supply one registered context")
    held = {
        family_id(redacted(text))
        for name,checksum in spec["exclude_splits"].items()
        for row in records(split_path(spec,name,checksum))
        for text in row["content"]
    }
    key_spec = spec["answer_keys"]
    with split_path(spec,key_spec["file"],key_spec["sha256"]).open(encoding="utf-8",newline="") as source:
        answers = {blank:int(option) for blank,option in csv.reader(source)}
    train_path = split_path(spec,spec["file"],spec["sha256"])

    @lru_cache(maxsize=6000)
    def target_tokens(term):
        return len(tokenizer.encode(term, add_special_tokens=False)) + 1

    with train_path.open(encoding="utf-8") as source:
        for i,line in enumerate(source):
            if not wanted:
                break
            location = wanted.pop(i,None)
            if location is None:
                continue
            row = json.loads(line)
            passage_index = location["passage_index"]
            text = row["content"][passage_index]
            context = redacted(text)
            family = family_id(context)
            blanks = BLANK.findall(text)
            if len(blanks) != 1 or not ordinary(text) or family in held or family != location["family"]:
                raise ValueError("ChID source context no longer matches the screened training draw")
            blank, = blanks
            options = row["candidates"]
            correct = answers[blank]
            if correct < 0 or correct >= len(options):
                raise ValueError("Published ChID option is outside its candidate list")
            gold = options[correct]
            if not eligible_term(gold):
                raise ValueError("The published answer is outside the registered language scope")
            foils = []
            for foil in options:
                if foil == gold or not eligible_term(foil):
                    continue
                size = target_tokens(gold)/target_tokens(foil)
                if rules["min_length_ratio"] <= size <= rules["max_length_ratio"]:
                    foils.append((abs(target_tokens(gold)-target_tokens(foil)),fingerprint([family,foil]),foil))
            if not foils:
                raise ValueError("No length-matched official distractor for the registered blank")
            rejected = min(foils)[2]
            first, second = (gold, rejected) if int(family[:8], 16) % 2 else (rejected, gold)
            prompt = f"{context}\n\n填入符合这段话语义的一项。只写成语。\n{first} / {second}"
            messages = [dict(role="user", content=prompt)]
            if within_budget(messages, [gold, rejected], tokenizer, training) is None:
                raise ValueError("The registered source no longer fits training")
            native = dict(task=TASK, answer_key=gold, labels=[gold, rejected], passage_index=passage_index,
                          publisher_gold_index=correct, foil_index=options.index(rejected))
            if profile == "preference":
                native["profile"] = profile
            yield dict(source_row=i, source_id=blank, family=family, category="boundary", language="zh",
                       messages=messages, raw_question=context, chosen=gold, rejected=rejected, native=native)
    if wanted:
        raise ValueError("ChID training locations are missing from the pinned corpus")
