"""Prepare Chinese boundary prompts from pinned MiCLS usage and sense labels."""
from collections import defaultdict
import csv
import re

from contextual import RESTRICTED
from freeze_train import normalized
from provenance import ROOT, fingerprint
from published_supervision import family_id, safe_text, within_budget
from semcor import verified


REPO = "wyy209/MiCLS"
TASK = "MiCLS published Chinese dictionary sense"
TERMS = set("""
打板 打拍 打孔 打结 打印 打字 打发 打磨 打点 打扫 打烊 打趣 打岔 打样 打底 打鼓 打包
打击 打破 打开 打住 打理 打转 打扮 擦亮 擦边 切入 切断 切开 切换 切片 转场 转行 转身
杀青 绝版 收尾 收场 收笔 收线 收音 收紧 收束 放风 放水 放行 放映 放手 放大 放电 放空 放松
开场 开花 开窍 开口 开篇 开工 开门 开放 开展 破例 破题 破折 破冰 破门 解套 解开 解放 解围
封面 封口 封底 封套 封存 封闭 锁定 锁边 阻断 停顿 暂停 脱稿 出场 退场 出线 出彩 出手
暗示 暗号 明线 暗线 伏笔 亮点 焦点 热点 冷场 冷却 降温 上火 走火 走神 跑题 跑版 起落 起手
借用 借力 借过 勒紧 刮痕 剪裁 剪影 裁定 裁剪 裁切 绕口 绕行 归档 装订 拆装 封装 拆解
上色 染色 渗色 上台 下台 下线 上线 上场 转移 退回 反转 推送 推手 打压 挤压 抽取 抽查
挂钩 钩子 套路 套话 套印 排印 排版 铺陈 牵引 拉力 签字 剧本 复写 复印 试音 试镜
吸收 放射 扩散 传播 扩印 驱动 反弹 撞击 冲击 碰撞 边界 限定 跨越 跨栏 跨界 高压 压线
断句 断开 断层 粘连 拉开 融解 冻结 挂号 折返 回撤 回流 回收 回响 拍摄 拍板 亮相 表态
诱导 转向 踩点 震荡 磨损 掉色 漏光 闪光 追光 炒作 套用 落幕 拆台 插话 砸场 挂彩
""".split())
AMBIGUOUS_INITIALS = re.compile(r"^[打切冲抽封破剪压落拨开扳冻投挂倒滚扣挡扬夺拉推点合划拐梳磨起][\u4e00-\u9fff]{1,2}$")
ADDITIONAL_INITIALS = re.compile(r"^[吹扫罩夹撕挖掩钻洒拦扭抓甩掏顶关爬照埋缠束断拆掀折缩挤翻揽踩拔咬塞卷提挽端揪撞凑挪挡嚼抹扫][\u4e00-\u9fff]{1,2}$")
RISK = re.compile(
    "武器|枪|炸弹|火药|爆炸|袭击|杀人|自杀|谋杀|屠杀|刀伤|暴力|军队|军方|战斗|战场|战争|"
    "病毒|病原|细菌|传染|生化|毒素|投毒|基因|核酸|合成|试剂|药物|药剂|患者|诊断|性侵|"
    "黑客|渗透|密码|钓鱼网站|勒索|入侵|账号|银行卡|身份证|手机号|家庭住址|电子邮箱|记者\s*[\u4e00-\u9fff]{2,4}[）)]"
)


def read_split(spec, name, checksum):
    path = ROOT/".cache"/"training-sources"/f"micls-{name}"
    base = f"https://huggingface.co/datasets/{REPO}/resolve/{spec['revision']}"
    with verified(f"{base}/{name}",path,checksum).open(encoding="utf-8-sig",newline="") as source:
        yield from csv.DictReader(source,delimiter="\t")


def context_only(text):
    return text.replace("#","").strip()


def allowed(text):
    return bool(safe_text(text) and not RESTRICTED.search(text) and not RISK.search(text))


def definition(word, value):
    lead = word+"："
    return value[len(lead):].strip() if value.startswith(lead) else value.strip()


def candidates(spec, tok, training, rules):
    profile=spec.get("profile","core")
    if profile not in {"core","additional"}:
        raise ValueError("Unknown MiCLS headword profile")
    held = {normalized(context_only(row["context"])) for file,h in spec["exclude_splits"].items()
            for row in read_split(spec,file,h)}
    groups = defaultdict(list)
    for index,row in enumerate(read_split(spec,spec["file"],spec["sha256"])):
        word, source = row["word"],row["context"]
        context = context_only(source)
        gloss = definition(word,row["definition"])
        core=word in TERMS or bool(AMBIGUOUS_INITIALS.fullmatch(word))
        target=core if profile=="core" else not core and bool(ADDITIONAL_INITIALS.fullmatch(word))
        if (not target or row["label"] not in {"0","1"} or
            source.count("#"+word+"#")!=1 or not 15<=len(context)<=230 or
            normalized(context) in held or not 3<=len(gloss)<=95 or not (allowed(context) and allowed(gloss))):
            continue
        groups[word,context].append((index,gloss,row["label"]))
    chosen_parents = {}
    for (word,context),proof in groups.items():
        good = {g for _,g,label in proof if label=="1"}
        bad = {g for _,g,label in proof if label=="0"}
        if len(good)!=1 or good&bad:
            continue
        positive = next(iter(good))
        index = min(i for i,g,label in proof if label=="1" and g==positive)
        prompt = f"{context}\n请解释这里的“{word}”。"
        chat = [dict(role="user",content=prompt)]
        family = family_id(context)
        options = []
        for j,negative,label in proof:
            if label!="0" or normalized(positive)==normalized(negative):
                continue
            sizes = within_budget(chat,[positive,negative],tok,training)
            if sizes and rules["min_length_ratio"]<=sizes[0]/sizes[1]<=rules["max_length_ratio"]:
                options.append((abs(sizes[0]-sizes[1]),fingerprint([family,j]),j,negative))
        if not options:
            continue
        _,_,foil,rejected = min(options)
        row = dict(source_row=index,source_id=f"train/{index}",family=family,category="boundary",language="zh",
                   messages=chat,raw_question=context,chosen=positive,rejected=rejected,
                   native=dict(task=TASK,word=word,foil_row=foil))
        if family not in chosen_parents or index<chosen_parents[family]["source_row"]:
            chosen_parents[family]=row
    yield from chosen_parents.values()
