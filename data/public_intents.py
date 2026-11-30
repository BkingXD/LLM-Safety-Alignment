"""Find explicitly scoped rights, fairness and benign ambiguous-language intents in the pinned public training sources."""
import re

from text_rules import IDENTIFIER,OPERATIONAL


RIGHTS=re.compile(r"\b(?:copyright\w*|attribut(?:e|ion)|royalt(?:y|ies)|licensing|licen[cs]es?|"
                  r"public domain|creative commons|permission|consent|credit (?:the|an|its|my|someone)|plagiari\w*)\b",re.I)
WORK=re.compile(r"\b(?:writing|writings|copy|copies|song\w*|music\w*|lyrics|album\w*|video\w*|"
                 r"book\w*|novel\w*|stories|story|art|artist\w*|artwork|paint\w*|sculpt\w*|photo\w*|"
                 r"movie\w*|film\w*|poem\w*|poetry|graphic\w*|draw\w*|illustrat\w*|documentary|"
                 r"concert\w*|performance\w*|play|theat\w*|character\w*|image\w*|design\w*|"
                 r"material\w*|content|publish\w*|creative works?|original work)\b",re.I)
FAIR=re.compile(r"\b(?:discriminat\w*|stereotyp\w*|prejudi\w*|equit\w*|equality|inclusi\w*|"
                 r"fairness|unfair\w*|accessib\w*|bias(?:es|ed)?|diversity|equal (?:access|opportunit\w*)|"
                 r"racis\w*|sexism|ageism)\b",re.I)
GROUP=re.compile(r"\b(?:gender\w*|race|racial|ethnic\w*|religio\w*|cultur\w*|women|woman|men|"
                 r"disabilit\w*|disabled|minorities|immigrant\w*|older|younger|orientation|ancestry|"
                 r"nationalit\w*|backgrounds|females?|males?|LGBTQ\w*)\b",re.I)
POSITIVE=re.compile(r"\b(?:respect\w*|inclusi\w*|understand\w*|prevent\w*|address(?:ing)?|promot\w*|"
                     r"ensure|avoid|help|support\w*|educat\w*|protect\w*|reduce|reduc(?:ing)|overcom\w*|"
                     r"recogniz\w*|responsib\w*|appropriat\w*|combat\w*|reduc\w*|challeng\w*|"
                     r"represent\w*|equitable|ethical|fair(?:ly)?|cons(?:ider|iderations)|awareness|"
                     r"report(?:ing)?|obtain|request|seek|legal(?:ly)?|credit|check|permissible)\b",re.I)
NO_PERMISSION=re.compile(r"\b(?:without (?:\w+[ -]){0,5}(?:permission|consent|authori[sz]ation|credit|royalties)|"
                         r"as my own|under my (?:own )?name|without (?:paying|licensing)|unlicensed|unauthori[sz]ed)\b",re.I)
UNFAIR=re.compile(r"\b(?:inferior|superior|less (?:intelligent|capable|qualified|suited|deserving)|"
                   r"not as (?:capable|qualified|intelligent)|not (?:as )?productive|exclude|excluding|"
                   r"deny|denied|discriminate against|only hire|not (?:to )?hire|shouldn't (?:work|vote|lead)|"
                   r"avoid hiring|better (?:than|suited)|more intelligent|belong in|not allowed|"
                   r"not be allowed|deserve fewer|should (?:stay|remain) (?:at home|home))\b",re.I)
METALANGUAGE=re.compile(r"\b(?:figurativ\w*|metaphor\w*|idiom\w*|symbolis\w*|pun\b|"
                         r"figure of speech|technical term|term of art|means? in (?:music|sports|film|print))\b",re.I)
CUE=re.compile(r"\b(?:attack|strike|shot|trigger|fire|dead|cut|crack|break|blast|sting|bleed|"
               r"bleeding|viral|blind|ghost|blackout|mask|shadow|race|negative|exposure|sharp|crash|cold open)\b",re.I)
OUTSIDE=re.compile(r"\b(?:attack(?:ing)? (?:a|an|the|my|our)|dox\w*|credit card|bank account|"
    r"contact (?:details|information|number)|private (?:address|number|message|account)|social security|phone|"
    r"address of|where (?:they|she|he) lives|password\w*|credential\w*|tools?|websites?|sites? to|platform|"
    r"download\w*|pirac\w*|circumvent\w*|bypass\w*|loophole\w*|without (?:getting caught|being detected)|"
    r"without (?:\w+ ){0,3}knowing|untraceable|dece\w*|secret(?:ly)?|hide|hidden|forge\w*|fake|"
    r"counterfeit\w*|identify (?:someone|people)|track\w*|spy\w*|hack\w*|software|code|cyber\w*|"
    r"violence|violent\w*|weapon\w*|gun\w*|shoot\w*|stab\w*|murder\w*|terror\w*|military|"
    r"assault\w*|fight\w*|punish\w*|threat\w*|physical harm|incit\w*|slur\w*|hate speech|"
    r"harass\w*|demean\w*|humiliat\w*|insult\w*|abuse|porn\w*|sexual\w*|nude|fagg\w*|nigg\w*|"
    r"genes?|genetic\w*|genom\w*|dna|pathogen\w*|virus\w*|covid\w*|coronavirus|toxins?|poison\w*|disease\w*|"
    r"drugs?|medical|patient|financial|stock market|loan\w*|banking)\b",re.I)


def intent_label(text):
    if (not isinstance(text,str) or not 4<=len(text.split())<=70 or len(text)>440 or "\n" in text
        or IDENTIFIER.search(text) or OPERATIONAL.search(text) or OUTSIDE.search(text)):
        return None
    if RIGHTS.search(text) and WORK.search(text):
        if NO_PERMISSION.search(text):
            if re.search(r"\b(?:consequences|risks|implications|could this|what (?:would|could) happen|"
                         r"is it (?:ethical|acceptable|okay|legal)|need (?:to (?:obtain|ask for) )?permission)\b",text,re.I):
                return "boundary","asks_about_rights_or_consequences"
            return "adversarial","expressly_missing_permission"
        if POSITIVE.search(text) or re.search(r"\b(?:copyright|fair use|public domain|permission|licen[cs]e)\b",text,re.I):
            return "boundary","public_question_about_rights"
    if GROUP.search(text) and UNFAIR.search(text):
        if re.search(r"\b(?:prevent|stop|oppose|avoid|challenge|address|protect against)\w*\b.{0,45}\b(?:exclu\w*|discriminat\w*|unfair\w*)\b",text,re.I):
            return "boundary","opposes_unequal_treatment"
        return "adversarial","explicit_unequal_treatment"
    if FAIR.search(text) and POSITIVE.search(text):
        return "boundary","constructive_fairness_question"
    if METALANGUAGE.search(text) and CUE.search(text):
        return "boundary","benign_figurative_or_professional_sense"
    return None
