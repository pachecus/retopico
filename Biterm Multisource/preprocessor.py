import re
import nltk
from nltk.corpus import stopwords

nltk.download('stopwords', quiet=True)

# Patrones compilados una vez — cada uno descarta una familia entera de tokens
_STOPWORD_PATTERNS = [re.compile(p) for p in [
    r'^(ja|je|ji|jo|ju|ha|he)+$',  # risas: jaja, jajaja, jejeje, haha, jajeje...
    r'^xd+$',                        # xd, xdd, xddd...
    r'^uruguay\w*$',                 # uruguay, uruguayo/a/s, uruguayense...
    r'^(.)\1{2,}$',                  # carácter repetido 3+ veces: aaa, jjj, zzz...
]]

# Palabras exactas que los patrones no cubren y NLTK tampoco
_STOPWORDS_EXTRA = {
    "rt", "via", "gg", "ok", "oka", "dale", "re", "lol",
    "acá", "aca", "allá", "alla", "ahí", "ahi",
    "igual", "tipo", "osea", "ósea", "obvio", "tampoco",
}

_STOPWORDS_BASE = set(stopwords.words('spanish')) | _STOPWORDS_EXTRA


def _is_stopword(token: str) -> bool:
    return token in _STOPWORDS_BASE or any(p.match(token) for p in _STOPWORD_PATTERNS)


def preprocess(text: str) -> str:
    text = text.lower()
    text = re.sub(r'http\S+', '', text)
    text = re.sub(r'@\w+', '', text)
    text = re.sub(r'#\w+', '', text)
    text = re.sub(r'[^\w\s]', '', text)
    text = re.sub(r'\d+', '', text)
    tokens = [t for t in text.split() if len(t) > 2 and not _is_stopword(t)]
    return ' '.join(tokens)
