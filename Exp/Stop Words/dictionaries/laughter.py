import re

PATTERNS: list[re.Pattern] = [
    re.compile(r"\b(ja)+\b"),
    re.compile(r"\b(je)+\b"),
    re.compile(r"\b(js)+\b"),
    re.compile(r"\bxd+\b"),
    re.compile(r"\b(lol)+\b"),
    re.compile(r"\bkk+\b"),
]
