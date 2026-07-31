import re
from normalizer import normalize
from dictionaries import laughter, slang
from dictionaries.spanish_common import WORDS as SPANISH_WORDS


_ALL_PATTERNS: list[re.Pattern] = laughter.PATTERNS + slang.PATTERNS

# URLs, menciones, hashtags
_CLEANUP_PATTERNS: list[re.Pattern] = [
    re.compile(r"https?://\S+"),
    re.compile(r"@\w+"),
    re.compile(r"#\w+"),
    re.compile(r"[^\w\s]"),
]


class StopWordsFilter:
    def filter(self, text: str) -> list[str]:
        for p in _CLEANUP_PATTERNS:
            text = p.sub(" ", text)
        text = normalize(text)
        for p in _ALL_PATTERNS:
            text = p.sub(" ", text)
        return [t for t in text.split() if t not in SPANISH_WORDS]
