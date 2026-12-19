"""Deterministic extractive provider for evaluation and the isolated public demo."""

import hashlib
import re

from app.agent.planner import EXPANSIONS
from app.provider import normalize
from app.schemas import Claim, Draft, Grade, Hit, Verdict

STOP = set(
    "a an and are as at be by can did do does for from how in is it long many of on or our the this to what when where which who with".split()
)


def terms(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.casefold())) - STOP


def select_sentences(question: str, hits: list[Hit]) -> list[Claim]:
    needed = terms(" ".join(EXPANSIONS.get(t, t) for t in terms(question)))
    candidates = [
        (hit.chunk_id, sentence, terms(sentence))
        for hit in hits
        for sentence in re.split(r"(?<=[.!?])\s+", hit.content)
    ]
    chosen = []
    while needed and candidates:
        chunk_id, sentence, words = max(candidates, key=lambda row: len(needed & row[2]))
        if not needed & words:
            return []
        chosen.append(Claim(statement=sentence, chunk_id=chunk_id, quote=sentence))
        needed -= words
    return chosen


class Baseline:
    def __init__(self, dimensions: int):
        self.dimensions = dimensions

    async def embed(self, texts: list[str], *, query: bool) -> list[list[float]]:
        vectors = []
        for text in texts:
            vector = [0.0] * self.dimensions
            for term in sorted(terms(text) or {"<empty>"}):
                index = int.from_bytes(
                    hashlib.blake2b(term.encode(), digest_size=8).digest(), "big"
                )
                vector[index % self.dimensions] += 1
            vectors.append(normalize(vector, self.dimensions))
        return vectors

    async def grade(self, question: str, hits: list[Hit]) -> Grade:
        chosen = select_sentences(question, hits)
        return Grade(sufficient=bool(chosen), chunk_ids=[c.chunk_id for c in chosen])

    async def synthesize(self, question: str, hits: list[Hit]) -> Draft:
        return Draft(claims=select_sentences(question, hits))

    async def verify(self, question: str, hits: list[Hit], draft: Draft) -> Verdict:
        return Verdict(
            answers_question=bool(draft.claims),
            supported=[c.statement == c.quote for c in draft.claims],
        )

    async def close(self) -> None:
        pass
