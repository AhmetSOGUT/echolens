"""Sparse, BM25-style term vectors: what lets search find exact terms (names, acronyms,
version numbers) that an embedding model blurs into their meaning.

A chunk's vector holds BM25's term-frequency part for each of its terms; Qdrant multiplies
it by each term's inverse document frequency (IDF), which it keeps up to date across the
whole index as chunks come and go. A query's vector marks each of its terms once. Needs no
model, so it works in every Hardware Profile.

Text is folded before it is split into terms, so the same word matches however it is typed:
case and diacritics are dropped (Turkish "Şirket" and "sirket" match; dotless ı counts as i).
Dotted and hyphenated terms ("1.20", "GPT-4o") are kept whole, and their parts too.
"""

import hashlib
import re
import unicodedata
from collections import Counter

# BM25's usual parameters; the average chunk (45 seconds of speech) has about 120 terms.
_K1 = 1.2
_B = 0.75
_AVERAGE_TERMS = 120

_TERM = re.compile(r"\w+(?:[.\-]\w+)*")
_PART = re.compile(r"\w+")


def fold(text: str) -> str:
    """Lower case, without diacritics."""
    decomposed = unicodedata.normalize("NFKD", text)
    bare = "".join(c for c in decomposed if not unicodedata.combining(c))
    return bare.casefold().replace("ı", "i")


def terms(text: str) -> list[str]:
    """The text's terms, in order, repeated as often as they occur."""
    found = []
    for match in _TERM.finditer(fold(text)):
        term = match.group()
        found.append(term)
        parts = _PART.findall(term)
        if len(parts) > 1:
            found.extend(parts)
    return found


def term_id(term: str) -> int:
    """A stable 32-bit id for a term: the sparse vector's index for it."""
    return int.from_bytes(hashlib.blake2b(term.encode(), digest_size=4).digest(), "big")


def document_vector(text: str) -> dict[int, float]:
    """A chunk's sparse vector: each term's BM25 term-frequency weight."""
    counts = Counter(terms(text))
    length = sum(counts.values())
    norm = _K1 * (1 - _B + _B * length / _AVERAGE_TERMS)
    vector: dict[int, float] = {}
    for term, count in counts.items():
        tid = term_id(term)
        vector[tid] = vector.get(tid, 0.0) + count * (_K1 + 1) / (count + norm)
    return vector


def query_vector(text: str) -> dict[int, float]:
    """A query's sparse vector: 1 for each of its terms."""
    return {term_id(term): 1.0 for term in set(terms(text))}
