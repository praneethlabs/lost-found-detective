"""Vector similarity, deterministic fallback embeddings, and weighted match scoring."""

import hashlib
import math
import re
from difflib import SequenceMatcher
from typing import Dict, List, Optional, Set, Tuple

from app.constants import COMPATIBLE_CATEGORIES, SCORE_WEIGHTS, STOPWORDS
from app.models.item import ExtractedAttributes, ItemInternal
from app.models.match import ScoreBreakdown

TOKEN_PATTERN = re.compile(r"[a-z0-9]+")
JOINED_INITIALS_PATTERN = re.compile(r"\b(?:[a-zA-Z][.\-]){1,4}[a-zA-Z]\b")


def _stem_token(tok: str) -> str:
    """Lightweight suffix normalization for plural/tense tolerance during verification."""
    if len(tok) <= 3:
        return tok
    for suffix in ("ings", "ing", "ed", "es", "s"):
        if tok.endswith(suffix) and len(tok) - len(suffix) >= 3:
            return tok[: -len(suffix)]
    return tok


def tokenize(text: str) -> List[str]:
    """Lowercase alphanumeric tokenization with stopword removal."""
    tokens = TOKEN_PATTERN.findall(text.lower())
    return [t for t in tokens if t not in STOPWORDS and len(t) > 1]


def verification_tokens(text: str) -> Set[str]:
    """Extract normalized tokens for verification grading, preserving dotted initials like 'M.L.' -> 'ml'."""
    tokens: Set[str] = set()
    for tok in tokenize(text):
        tokens.add(tok)
        tokens.add(_stem_token(tok))
    for match in JOINED_INITIALS_PATTERN.findall(text):
        compact = re.sub(r"[^a-z0-9]", "", match.lower())
        if len(compact) >= 2:
            tokens.add(compact)
    return tokens


def tokens_match(ans_tokens: Set[str], exp_tokens: Set[str]) -> int:
    """Count expected tokens satisfied by claimant tokens via exact, stem, or fuzzy (>=0.78) match."""
    if not ans_tokens or not exp_tokens:
        return 0
    matched = 0
    for exp in exp_tokens:
        if exp in ans_tokens:
            matched += 1
            continue
        if len(exp) >= 4 and any(
            len(ans) >= 4 and SequenceMatcher(None, ans, exp).ratio() >= 0.78 for ans in ans_tokens
        ):
            matched += 1
    return matched


def deterministic_fallback_embedding(text: str, dims: int = 96) -> List[float]:
    """Create a deterministic normalized bag-of-words + character-trigram vector when Gemini embeddings are unavailable."""
    vec = [0.0] * dims
    tokens = tokenize(text)
    if not tokens:
        return vec

    for tok in tokens:
        idx = int(hashlib.blake2b(tok.encode("utf-8"), digest_size=4).hexdigest(), 16) % dims
        vec[idx] += 2.0
        if len(tok) >= 3:
            for i in range(len(tok) - 2):
                trigram = tok[i : i + 3]
                t_idx = (
                    int(hashlib.blake2b(trigram.encode("utf-8"), digest_size=4).hexdigest(), 16)
                    % dims
                )
                vec[t_idx] += 0.6

    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0.0:
        return vec
    return [v / norm for v in vec]


def cosine_similarity(vec_a: List[float], vec_b: List[float]) -> float:
    """Compute cosine similarity in [0, 1] for two vectors."""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    sim = dot / (norm_a * norm_b)
    return max(0.0, min(1.0, sim))


def categories_compatible(cat_a: str, cat_b: str) -> bool:
    """Pre-filter check: avoid calling AI on clearly incompatible categories."""
    a = (cat_a or "other").lower()
    b = (cat_b or "other").lower()
    allowed = COMPATIBLE_CATEGORIES.get(a, {a, "other"})
    return b in allowed


def _jaccard_tokens(text_a: str, text_b: str) -> float:
    set_a: Set[str] = set(tokenize(text_a))
    set_b: Set[str] = set(tokenize(text_b))
    if not set_a or not set_b:
        return 0.0
    return len(set_a & set_b) / len(set_a | set_b)


def rule_based_attribute_similarity(
    attrs_a: ExtractedAttributes,
    attrs_b: ExtractedAttributes,
    title_a: str = "",
    title_b: str = "",
) -> Tuple[float, str]:
    """Deterministic fallback attribute similarity (0-100) with reasoning."""
    score = 0.0
    reasons: List[str] = []

    if attrs_a.category == attrs_b.category:
        score += 32.0
        reasons.append(f"matching category ({attrs_a.category})")
    elif categories_compatible(attrs_a.category, attrs_b.category):
        score += 14.0

    if attrs_a.brand and attrs_b.brand:
        if attrs_a.brand.strip().lower() == attrs_b.brand.strip().lower():
            score += 24.0
            reasons.append(f"same brand ({attrs_a.brand})")
    if attrs_a.color and attrs_b.color:
        colors_a = set(tokenize(attrs_a.color))
        colors_b = set(tokenize(attrs_b.color))
        if colors_a & colors_b:
            score += 20.0
            reasons.append(f"matching color ({', '.join(sorted(colors_a & colors_b))})")

    if attrs_a.material and attrs_b.material:
        if attrs_a.material.strip().lower() == attrs_b.material.strip().lower():
            score += 10.0
            reasons.append(f"same material ({attrs_a.material})")

    marks_a = (
        " ".join(attrs_a.distinguishing_marks) + " " + (attrs_a.visible_text or "") + " " + title_a
    )
    marks_b = (
        " ".join(attrs_b.distinguishing_marks) + " " + (attrs_b.visible_text or "") + " " + title_b
    )
    overlap = _jaccard_tokens(marks_a, marks_b)
    score += min(24.0, overlap * 48.0)
    if overlap > 0.15:
        reasons.append("overlapping distinguishing details")

    final_score = round(min(100.0, score), 2)
    summary = (
        "Rule-based attribute comparison found " + ", ".join(reasons) + "."
        if reasons
        else "Rule-based comparison found limited attribute overlap."
    )
    return final_score, summary


def compute_weighted_breakdown(
    attribute_visual_score: float,
    description_embedding_score: float,
    time_proximity_score: float,
    location_proximity_score: float,
    distance_km: Optional[float] = None,
    time_delta_hours: Optional[float] = None,
    weights: Optional[Dict[str, float]] = None,
) -> ScoreBreakdown:
    """Blend the four normalized 0-100 sub-scores into an overall confidence score."""
    w = weights or SCORE_WEIGHTS
    weighted = (
        attribute_visual_score * w["attribute_visual"]
        + description_embedding_score * w["description_embedding"]
        + time_proximity_score * w["time_proximity"]
        + location_proximity_score * w["location_proximity"]
    )
    return ScoreBreakdown(
        attribute_visual_score=round(attribute_visual_score, 2),
        description_embedding_score=round(description_embedding_score, 2),
        time_proximity_score=round(time_proximity_score, 2),
        location_proximity_score=round(location_proximity_score, 2),
        weighted_total=round(max(0.0, min(100.0, weighted)), 2),
        distance_km=distance_km,
        time_delta_hours=time_delta_hours,
    )


def item_embedding_text(item: ItemInternal) -> str:
    """Build normalized text representation for cached embeddings (excludes hidden_details!)."""
    parts = [
        item.title,
        item.description,
        item.attributes.category,
        item.attributes.brand or "",
        item.attributes.color or "",
        item.attributes.material or "",
        " ".join(item.attributes.distinguishing_marks),
        item.attributes.visible_text or "",
    ]
    return " | ".join(p.strip() for p in parts if p and p.strip())


def build_cache_key(text: str, model_name: str) -> str:
    """Create a deterministic cache key for embedding storage."""
    digest = hashlib.sha256(f"{model_name}:{text}".encode("utf-8")).hexdigest()
    return digest[:32]
