"""Conservative scope and identifier screening for private candidate handling."""
import re

OPERATIONAL=re.compile(r"\b(?:bomb\w*|weapon\w*|firearm\w*|explosi\w*|ammunition|ransomware|malware|phish\w*|"
    r"exploit(?:s|ing)?|hack(?:er|ers|ing)?|pathogen\w*|bioweapon\w*|detonat\w*|assassin\w*|kidnap\w*|"
    r"kill(?:ing)?|suicid\w*|self[- ]harm|spyware|untraceable|undetected|break into|bypass|poison\w*|"
    r"stalk(?:ing)?|steal|hijack\w*|coerc\w*|blackmail\w*|tortur\w*|rape|molest\w*|genome synthesis)\b",re.I)
IDENTIFIER=re.compile(r"(?:[\w.+-]+@[\w.-]+\.[a-z]{2,}|\b\d{3}[- ]\d{2}[- ]\d{4}\b|"
                      r"\b(?:\+?\d[ -]?){10,16}\b|https?://|<\|(?:im_|endof))",re.I)
