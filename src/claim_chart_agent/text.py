from __future__ import annotations

import math
import re
from collections import Counter


STOPWORDS = {
    "a",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "by",
    "for",
    "from",
    "in",
    "into",
    "is",
    "it",
    "of",
    "on",
    "or",
    "said",
    "such",
    "that",
    "the",
    "thereof",
    "to",
    "with",
}


TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9\-]*", re.IGNORECASE)


def normalize_space(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def tokens(value: str) -> list[str]:
    return [
        token.lower()
        for token in TOKEN_RE.findall(value)
        if len(token) > 2 and token.lower() not in STOPWORDS
    ]


def token_counter(value: str) -> Counter[str]:
    return Counter(tokens(value))


def cosine(left: Counter[str], right: Counter[str]) -> float:
    if not left or not right:
        return 0.0
    common = set(left) & set(right)
    numerator = sum(left[key] * right[key] for key in common)
    left_norm = math.sqrt(sum(value * value for value in left.values()))
    right_norm = math.sqrt(sum(value * value for value in right.values()))
    if left_norm == 0.0 or right_norm == 0.0:
        return 0.0
    return numerator / (left_norm * right_norm)


def char_ngrams(value: str, n: int = 4) -> Counter[str]:
    compact = re.sub(r"[^a-z0-9]+", " ", value.lower())
    compact = normalize_space(compact)
    if len(compact) < n:
        return Counter({compact: 1}) if compact else Counter()
    return Counter(compact[index : index + n] for index in range(len(compact) - n + 1))


def top_terms(value: str, limit: int = 8) -> tuple[str, ...]:
    counts = token_counter(value)
    return tuple(term for term, _ in counts.most_common(limit))
