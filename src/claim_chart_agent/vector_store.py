from __future__ import annotations

import json
import math
import re
import sqlite3
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from .models import RetrievalHit, StandardPassage
from .openai_api import embed_texts
from .text import cosine as sparse_cosine
from .text import token_counter, tokens


@dataclass(frozen=True)
class StandardChunk:
    source_path: str
    standard: str
    release: str
    section: str
    title: str
    page: int
    text: str


class SQLiteVectorStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.path)
        self.connection.row_factory = sqlite3.Row
        self._init_schema()

    def close(self) -> None:
        self.connection.close()

    def count(self) -> int:
        row = self.connection.execute("select count(*) as count from chunks").fetchone()
        return int(row["count"])

    def replace_chunks(self, chunks: list[StandardChunk], batch_size: int = 64) -> None:
        self.connection.execute("delete from chunks")
        for index in range(0, len(chunks), batch_size):
            batch = chunks[index : index + batch_size]
            embeddings = embed_texts([_embedding_text(chunk) for chunk in batch])
            rows = [
                (
                    chunk.source_path,
                    chunk.standard,
                    chunk.release,
                    chunk.section,
                    chunk.title,
                    chunk.page,
                    chunk.text,
                    json.dumps(embedding),
                )
                for chunk, embedding in zip(batch, embeddings, strict=True)
            ]
            self.connection.executemany(
                """
                insert into chunks
                (source_path, standard, release, section, title, page, text, embedding_json)
                values (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            self.connection.commit()

    def search(self, query: str, standard_filter: str = "", top_k: int = 8) -> list[RetrievalHit]:
        lexical_query = _expand_query(query)
        query_embedding = embed_texts([lexical_query])[0]
        rows = self.connection.execute(
            """
            select id, source_path, standard, release, section, title, page, text, embedding_json
            from chunks
            """
        ).fetchall()
        standard_filters = _standard_filter_terms(standard_filter)
        if standard_filters:
            rows = [
                row
                for row in rows
                if any(term in str(row["standard"]).lower() for term in standard_filters)
            ]
        sparse_query = token_counter(lexical_query)
        lexical_terms = _lexical_terms(lexical_query)
        lexical_phrases = _lexical_phrases(lexical_query)
        dense_candidates: list[tuple[sqlite3.Row, float, float, float]] = []
        lexical_candidates: list[tuple[sqlite3.Row, float, float, float]] = []

        for row in rows:
            embedding = json.loads(row["embedding_json"])
            semantic_score = _dense_cosine(query_embedding, embedding)
            passage_text = f"{row['standard']} {row['section']} {row['title']} {row['text']}"
            keyword_score = sparse_cosine(sparse_query, token_counter(passage_text))
            lexical_score = _lexical_score(passage_text, lexical_terms, lexical_phrases)
            dense_score = (0.82 * semantic_score) + (0.18 * keyword_score)
            dense_candidates.append((row, dense_score, keyword_score, semantic_score))
            lexical_candidates.append((row, lexical_score, keyword_score, semantic_score))

        dense_candidates.sort(key=lambda item: item[1], reverse=True)
        lexical_candidates.sort(key=lambda item: item[1], reverse=True)
        merged: dict[int, tuple[sqlite3.Row, float, float, float]] = {}
        candidate_limit = max(top_k * 5, 30)
        for rank, (row, dense_score, keyword_score, semantic_score) in enumerate(
            dense_candidates[:candidate_limit],
            start=1,
        ):
            reciprocal_rank_bonus = 1.0 / (rank + 60)
            merged[int(row["id"])] = (
                row,
                dense_score + reciprocal_rank_bonus,
                keyword_score,
                semantic_score,
            )
        for rank, (row, lexical_score, keyword_score, semantic_score) in enumerate(
            lexical_candidates[:candidate_limit],
            start=1,
        ):
            reciprocal_rank_bonus = 1.0 / (rank + 60)
            existing = merged.get(int(row["id"]))
            combined_score = (0.48 * semantic_score) + (0.20 * keyword_score) + (0.32 * lexical_score)
            combined_score += reciprocal_rank_bonus
            if existing:
                merged[int(row["id"])] = (
                    row,
                    max(existing[1], combined_score),
                    max(existing[2], keyword_score),
                    semantic_score,
                )
            else:
                merged[int(row["id"])] = (row, combined_score, keyword_score, semantic_score)

        hits = [_row_to_hit(query, *candidate) for candidate in merged.values()]
        return sorted(hits, key=lambda hit: hit.score, reverse=True)[:top_k]

    def _init_schema(self) -> None:
        self.connection.execute(
            """
            create table if not exists chunks (
              id integer primary key autoincrement,
              source_path text not null,
              standard text not null,
              release text not null,
              section text not null,
              title text not null,
              page integer not null,
              text text not null,
              embedding_json text not null
            )
            """
        )
        self.connection.execute("create index if not exists idx_chunks_standard on chunks(standard)")
        self.connection.commit()


def _embedding_text(chunk: StandardChunk) -> str:
    return (
        f"Standard: {chunk.standard}\n"
        f"Release: {chunk.release}\n"
        f"Section: {chunk.section} {chunk.title}\n"
        f"Page: {chunk.page}\n"
        f"{chunk.text}"
    )


def _dense_cosine(left: list[float], right: list[float]) -> float:
    if not left or not right:
        return 0.0
    numerator = sum(a * b for a, b in zip(left, right, strict=False))
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    if left_norm == 0.0 or right_norm == 0.0:
        return 0.0
    return numerator / (left_norm * right_norm)


def _row_to_hit(
    query: str,
    row: sqlite3.Row,
    score: float,
    keyword_score: float,
    semantic_score: float,
) -> RetrievalHit:
    passage_text = f"{row['standard']} {row['section']} {row['title']} {row['text']}"
    matched_terms = tuple(sorted(set(tokens(query)) & set(tokens(passage_text))))
    passage = StandardPassage(
        standard=row["standard"],
        section=row["section"],
        title=row["title"],
        text=row["text"],
        keywords=matched_terms,
        release=row["release"],
        page=int(row["page"]),
        source_path=row["source_path"],
    )
    return RetrievalHit(
        passage=passage,
        score=score,
        keyword_score=keyword_score,
        semantic_score=semantic_score,
        matched_terms=matched_terms,
    )


def _lexical_terms(query: str) -> Counter[str]:
    counts = token_counter(query)
    return Counter({term: count for term, count in counts.items() if len(term) >= 4})


def _standard_filter_terms(standard_filter: str) -> tuple[str, ...]:
    if not standard_filter:
        return ()
    parts = re.split(r"[,;]", standard_filter)
    return tuple(part.strip().lower() for part in parts if part.strip())


def _expand_query(query: str) -> str:
    additions: list[str] = []
    lowered = query.lower()
    multi_cell_query = ("neighbor" in lowered or "neighbour" in lowered) or (
        "second cell" in lowered and ("resource information" in lowered or "radio resources" in lowered)
    )
    if multi_cell_query:
        additions.extend(
            [
                "neighbor neighbour neighboring neighbouring neighbour cell neighbour cells neighboring cells",
                "neigh cell config neighcellconfig neighbour cell configuration",
            ]
        )
    if "resource information" in lowered or "radio resources" in lowered:
        additions.extend(
            [
                "resource information radio resource radio resources resource elements",
                "configuration information information element resource configuration",
            ]
        )
    if "cell-specific reference signal" in lowered or "reference signal" in lowered:
        additions.append("cell specific reference signal reference signals antenna port resource element")
    if "transmit" in lowered or "transmitted" in lowered:
        additions.append("transmit transmitted transmission broadcast provide provided")
    if any(term in lowered for term in ("modulo", "dividend", "divisor", "resultant", "start position", "specific index")):
        additions.extend(
            [
                "pdcch search space control channel element cce aggregation level pdcch candidates",
                "ue specific search space variable defined slot number radio frame rnti",
                "number pdcch candidates monitor search space aggregation level",
            ]
        )
    if "control information" in lowered or "physical downlink control channel" in lowered or "pdcch" in lowered:
        additions.append("physical downlink control channel procedures pdcch assignment procedure dci formats")
    return " ".join([query, *additions])


def _lexical_phrases(query: str) -> tuple[str, ...]:
    normalized = " ".join(tokens(query))
    words = normalized.split()
    phrases: list[str] = []
    for size in (4, 3, 2):
        for index in range(0, max(len(words) - size + 1, 0)):
            phrase = " ".join(words[index : index + size])
            if _phrase_has_signal(phrase):
                phrases.append(phrase)
    return tuple(dict.fromkeys(phrases))


def _phrase_has_signal(phrase: str) -> bool:
    signal_roots = (
        "cell",
        "resource",
        "reference",
        "signal",
        "transmit",
        "neighbor",
        "neighbour",
        "information",
        "radio",
        "processor",
        "memory",
        "transceiver",
    )
    return any(root in phrase for root in signal_roots)


def _lexical_score(text: str, query_terms: Counter[str], query_phrases: tuple[str, ...]) -> float:
    if not query_terms:
        return 0.0
    text_lower = text.lower()
    text_terms = token_counter(text_lower)
    term_overlap = sum(min(query_terms[term], text_terms.get(term, 0)) for term in query_terms)
    weighted_overlap = sum(
        min(query_terms[term], text_terms.get(term, 0)) * (1.5 if _is_technical_term(term) else 1.0)
        for term in query_terms
    )
    term_score = weighted_overlap / max(sum(query_terms.values()), 1)
    phrase_hits = sum(1 for phrase in query_phrases if re.search(rf"\b{re.escape(phrase)}\b", text_lower))
    phrase_score = phrase_hits / max(len(query_phrases), 1)
    coverage_score = len(set(query_terms) & set(text_terms)) / max(len(query_terms), 1)
    concept_score = _concept_bridge_score(query_terms, text_lower)
    return min(
        (0.38 * term_score) + (0.26 * phrase_score) + (0.16 * coverage_score) + (0.20 * concept_score),
        1.0,
    )


def _concept_bridge_score(query_terms: Counter[str], text_lower: str) -> float:
    query_words = set(query_terms)
    score = 0.0
    query_neighbor = bool(
        {"neighbor", "neighboring", "neighbour", "neighbouring", "neighcellconfig"} & query_words
    )
    text_neighbor = any(term in text_lower for term in ("neighbor", "neighbour", "neighcell"))
    query_info = bool({"information", "configuration", "resource", "resources"} & query_words)
    text_info = any(term in text_lower for term in ("information", "configuration", "resource"))
    if query_neighbor and text_neighbor and query_info and text_info:
        score += 0.75
    query_reference = "reference" in query_words and "signal" in query_words
    text_reference = "reference signal" in text_lower or "reference signals" in text_lower
    if query_reference and text_reference:
        score += 0.25
    query_formula = bool({"modulo", "dividend", "divisor", "resultant", "index"} & query_words)
    text_search_space = "search space" in text_lower and ("pdcch" in text_lower or "cce" in text_lower)
    if query_formula and text_search_space:
        score += 0.65
    return min(score, 1.0)


def _is_technical_term(term: str) -> bool:
    return any(
        marker in term
        for marker in (
            "cell",
            "resource",
            "reference",
            "signal",
            "transmit",
            "neighbor",
            "neighbour",
            "radio",
            "transceiver",
            "processor",
            "memory",
        )
    )
