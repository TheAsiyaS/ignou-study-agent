"""Small text tools: exact-quote checks and keyword search (BM25)."""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter

STOP = set(
    "a an and are as at be been by can for from has have in into is it its of on or that the their this "
    "to was were which who whom whose with what when where why how one following not explain define "
    "describe discuss write give example examples suitable brief briefly detail".split()
)


def plain(text: str) -> str:
    t = unicodedata.normalize("NFKC", text).lower()
    return re.sub(r"[^a-z0-9\u0370-\u03ff]+", " ", t).strip()


def has_quote(quote: str, source: str, min_words: int = 4) -> bool:
    """True when the quote really is in the source. Spacing and punctuation are ignored."""
    q = plain(quote).replace(" ", "")
    return len(plain(quote).split()) >= min_words and q in plain(source).replace(" ", "")


def stem(w: str) -> str:
    for end in ("ations", "ation", "ments", "ment", "ings", "ing", "ies", "ism", "ist", "ed", "es", "s"):
        if w.endswith(end) and len(w) - len(end) >= 4:
            return w[: -len(end)]
    return w


def words(text: str) -> list[str]:
    return [stem(w) for w in plain(text).split() if w not in STOP and len(w) > 1]


class Search:
    def __init__(self, docs: dict[str, str]):
        self.tf = {k: Counter(words(v)) for k, v in docs.items()}
        self.size = {k: sum(c.values()) or 1 for k, c in self.tf.items()}
        self.avg = sum(self.size.values()) / max(1, len(self.size))
        self.df = Counter(w for c in self.tf.values() for w in c)

    def top(self, query: str, k: int = 5) -> list[tuple[str, float]]:
        n = len(self.tf)
        score: dict[str, float] = {}
        for w in set(words(query)):
            if w not in self.df:
                continue
            idf = math.log(1 + (n - self.df[w] + 0.5) / (self.df[w] + 0.5))
            for d, c in self.tf.items():
                if f := c.get(w):
                    norm = f + 1.4 * (0.4 + 0.6 * self.size[d] / self.avg)
                    score[d] = score.get(d, 0) + idf * f * 2.4 / norm
        return sorted(score.items(), key=lambda x: (-x[1], x[0]))[:k]
