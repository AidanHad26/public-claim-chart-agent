from __future__ import annotations

from dataclasses import dataclass

from .models import RetrievalHit, StandardPassage
from .text import char_ngrams, cosine, token_counter, tokens


@dataclass
class HybridRetriever:
    passages: list[StandardPassage]

    def search(self, query: str, abstract: str = "", top_k: int = 5) -> list[RetrievalHit]:
        query_tokens = token_counter(query)
        query_ngrams = char_ngrams(query)
        abstract_tokens = token_counter(abstract)
        scored: list[RetrievalHit] = []

        for passage in self.passages:
            passage_text = " ".join(
                [passage.standard, passage.section, passage.title, passage.text, " ".join(passage.keywords)]
            )
            passage_tokens = token_counter(passage_text)
            passage_ngrams = char_ngrams(passage_text)
            keyword_score = cosine(query_tokens, passage_tokens)
            semantic_score = cosine(query_ngrams, passage_ngrams)
            context_score = cosine(abstract_tokens, passage_tokens)
            score = (0.78 * keyword_score) + (0.17 * semantic_score) + (0.05 * context_score)
            matched_terms = tuple(sorted(set(tokens(query)) & set(tokens(passage_text))))
            scored.append(
                RetrievalHit(
                    passage=passage,
                    score=score,
                    keyword_score=keyword_score,
                    semantic_score=semantic_score,
                    matched_terms=matched_terms,
                )
            )

        return sorted(scored, key=lambda hit: hit.score, reverse=True)[:top_k]
