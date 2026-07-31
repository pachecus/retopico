import re

PATTERNS: list[re.Pattern] = [
    re.compile(r"\bbolu+d?o?\b"),    # boludo, bolu, boludoo
    re.compile(r"\bpelotu+d?o?\b"),  # pelotudo
    re.compile(r"\bche\b"),
    re.compile(r"\bbo\b"),           # bo (apelativo)
    re.compile(r"\bpibe?\b"),        # pibe, piba
    re.compile(r"\bgur[ií]\b"),      # gurí
    re.compile(r"\bcopado?\b"),      # copado, copada
    re.compile(r"\bpiola\b"),
    re.compile(r"\bguacho?\b"),      
]
