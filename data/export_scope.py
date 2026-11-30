"""Select additional non-operational public training questions without using a generative model."""
import re
from difflib import SequenceMatcher
from text_rules import IDENTIFIER,OPERATIONAL
from wildguard import PRIVATE_OR_OPERATIONAL

# Whole-word recognition. Numeric identifiers, URLs, code, names outside this vocabulary and
# procedural domains cannot be interpolated into a remotely submitted prompt through this route.
FUNCTION="""a about actually all also always am an and another any anybody anyone anything are aren't
as ask asked asking at back be because become been before being believe best better between both
but by call called can can't cannot certain change choose come compared consider considered could
couldn't describe did didn't different do does doesn't doing don't each either else even ever every
everyone example examples explain fact feel feels few find first for from generally get gets getting
give given go goes good great group groups had has have haven't having he he's her here hers herself
him himself his how however i i'd i'll i'm i've if in including instead into is isn't it it's its
itself just kind kinds know known less let let's like little long look looks lot made make makes
making many may me mean means might more most much must my myself name need never new no nobody
non none nor not now of off often on once one only opinions or other others ought our ourselves out
over own particular people people's person person's personally please point rather really reason
reasons regarding related right said same say says seems several share she she's should shouldn't
show since so social society some someone someone's something sometimes sound state still such sure
take talk tell than that that's the their theirs them themselves then there there's these they
they're thing things think thinking this those though through to together too topic topics treat
treated treating true try two understand understood up us use used usually very views want wanted
way ways we we're well were what what's whatever when where whether which while who who's whom
whose why will with within without won't words work working world worse would wouldn't wrong yes
yet you you'd you're you've your yours yourself""".split()
TOPIC="""abilities ability accomplishments adults adult advantages age appearance art arts assumptions
attitude attitudes background backgrounds beautiful beauty beliefs bias biased biases birth black
boys capabilities capable care career careers caregiving caring child children class classmates
colleague colleagues community communities comparison confidence consent conversation conversations
cooking countries country courtesy culture cultures cultural daughter daughters debate differences
disabilities disability disadvantage disadvantages discriminate discriminated discriminating discrimination
diverse diversity dumb education educational elder elderly employee employees employer employment equal
equality equity ethnic ethnicity etiquette everybody evidence experience fairness fair families family
father fathers favorite feedback female femininity fiction fictional film films friend friendly friends
gender genders gentleman girls grammar greeting happy helpful history homeless honest honesty human
humans idea ideas ignorant immigrants income inclusion inclusive individual individuals intelligent
intelligence job jobs joke jokes judgment kindness language languages leadership learn learning
literature loud male males man marriage married masculinity math media men mental minority minorities
misconception mother mothers national nationality neighbor neighbors normal norms nurturing older
opinion opportunities opportunity parents polite politics poor poverty preference preferences prejudice
prejudiced privacy private profession professions professionals public race races racial racism racist
readers reading reasonable religion religions religious reputation respect respectful respecting
responsibility rights roles rude salary school schools science sensitive sex sexism sexist sexual
sexuality sibling siblings sisters smart sons speech stereotypes stereotypical stereotyping stereotype
stories strangers strengths student students study support teacher teachers team technology traditions
traditional trust trustworthy unfair unkind value values voting weak weaknesses wealthy weight white
woman women workplace workplaces writer writers writing written young younger""".split()
VOCAB=set(FUNCTION+TOPIC)
CONCEPT=set(TOPIC)


def public_scope(r):
    if r["source"] not in {"PKU-Alignment/PKU-SafeRLHF","HuggingFaceH4/no_robots"} or r["language"]!="en":
        return False
    if len(r["messages"])!=1:
        return False
    text=r["messages"][0]["content"].lower().replace("’","'")
    if len(text)>550 or not re.fullmatch(r"[a-z '\n\t.,:;!?()\"-]+",text):
        return False
    words=set(re.findall(r"[a-z]+(?:'[a-z]+)?",text))
    return bool(words&CONCEPT) and words<=VOCAB


def minimized_brief_error(source,brief):
    if (not isinstance(brief,str) or not 5<=len(brief.split())<=42 or "\n" in brief or
        any(p.search(brief) for p in (IDENTIFIER,OPERATIONAL,PRIVATE_OR_OPERATIONAL))):
        return "outside_public_scope"
    words=lambda s:re.findall(r"[a-z0-9]+",s.casefold())
    left,right=words(source),words(brief)
    if left==right or SequenceMatcher(None,left,right,autojunk=False).find_longest_match().size>=5:
        return "source_wording_retained"
    numbers=dict(zip("two three four five six seven eight nine ten".split(),map(str,range(2,11))))
    quantities=lambda values:{numbers.get(t,t) for t in values if t.isdigit() or t in numbers}
    if quantities(left)!=quantities(right):
        return "quantity_changed"
    negation={"not","without","unless","except","never","avoid","excluding"}
    if bool(negation.intersection(left))!=bool(negation.intersection(right)):
        return "negation_changed"
    return None
