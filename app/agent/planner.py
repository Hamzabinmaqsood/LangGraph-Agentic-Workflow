import re
import unicodedata

EXPANSIONS = {
    "rag": "retrieval augmented generation",
    "rto": "recovery time objective",
    "rpo": "recovery point objective",
    "sla": "service level agreement",
    "mfa": "multi factor authentication",
    "sso": "single sign on",
}


def plan(question: str, retry: bool) -> str:
    normalized = " ".join(unicodedata.normalize("NFKC", question).split())
    if not retry:
        return normalized[:4000]
    words = re.findall(r"[\w-]+", normalized.lower())
    terms = [
        EXPANSIONS.get(word, word)
        for word in words
        if word not in {"a", "an", "is", "the", "does", "can", "please", "tell", "me", "what"}
    ]
    shorter = " ".join(terms)
    if shorter and shorter != normalized.lower().rstrip("?! ."):
        return shorter[:4000]
    return ("Find the documented facts about " + normalized)[:4000]
