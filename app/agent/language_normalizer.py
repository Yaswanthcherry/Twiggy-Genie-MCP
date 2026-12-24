from __future__ import annotations

import re
from pydantic import BaseModel, Field


class NormalizedInput(BaseModel):
    original_text: str
    normalized_text: str
    detected_language: str = "en"
    reply_language: str = "en"
    spice_hint: str | None = None  # low | medium | high
    quantity_hint: int | None = None
    max_price_hint: float | None = None
    allergen_mentions: list[str] = Field(default_factory=list)
    diet_mentions: list[str] = Field(default_factory=list)
    is_affirmative: bool = False
    is_negative: bool = False
    intent_action: str = "search"  # order | search | edit_quantity | swap | clear_cart | cancel | track | view_cart | confirm


_NUMBER_WORDS: dict[str, int] = {
    "one": 1,
    "ek": 1,
    "oka": 1,
    "two": 2,
    "do": 2,
    "rendu": 2,
    "three": 3,
    "teen": 3,
    "moodu": 3,
    "four": 4,
    "char": 4,
    "nalugu": 4,
    "five": 5,
    "paanch": 5,
    "aidu": 5,
}

_ALLERGEN_KEYWORDS: dict[str, str] = {
    "peanut": "peanut",
    "peanuts": "peanut",
    "moongphali": "peanut",
    "mungfali": "peanut",
    "palli": "peanut",
    "nut": "tree_nut",
    "nuts": "tree_nut",
    "cashew": "tree_nut",
    "almond": "tree_nut",
    "dairy": "dairy",
    "milk": "dairy",
    "doodh": "dairy",
    "gluten": "gluten",
    "wheat": "gluten",
    "soy": "soy",
    "sesame": "sesame",
    "shellfish": "shellfish",
}

_TELUGU_MARKERS = {"naku", "edayina", "tinalani", "undi", "konchem", "cheyi", "chey", "ga", "kavali", "avunu", "vaddu", "rendu", "oka", "inka"}
_HINGLISH_MARKERS = {
    "hai", "chahiye", "karo", "ek", "plate", "kam", "teekha", "mirchi",
    "haan", "nahi", "aur", "banao", "bhejo", "kardo", "kuch", "bhi", "pina", "peena",
}

_PHRASE_REPLACEMENTS: list[tuple[str, str]] = [
    (r"\bnaku\s+edayina\b", "want something"),
    (r"\btinalani\s+undi\b", "want to eat"),
    (r"\bnaku\b", ""),
    (r"\bedayina\b", "something"),
    (r"\btinalani\b", "to eat"),
    (r"\bundi\b", ""),
    (r"\bkonchem\s+spicy\s+ga\b", "moderately spicy"),
    (r"\bspicy\s+ga\b", "spicy"),
    (r"\bkonchem\b", "a little"),
    (r"\bga\b", ""),
    (r"\border\s+cheyi\b", "order"),
    (r"\bcheyi\b", "please do"),
    (r"\bchey\b", "please do"),
    (r"\bkavali\b", "want"),
    (r"\bek\s+plate\b", "1 plate"),
    (r"\bpeanut\s+allergy\s+hai\b", "have peanut allergy"),
    (r"\ballergy\s+hai\b", "have allergy"),
    (r"\bkam\s+teekha\b", "less spicy"),
    (r"\bteekha\b", "spicy"),
    (r"\bchahiye\b", "want"),
    (r"\bkaro\b", "do"),
    (r"\bkardo\b", "do"),
    (r"\bpina\s+hai\b", "want to drink"),
    (r"\bpeena\s+hai\b", "want to drink"),
    (r"\bmake\s+it\b", "set quantity to"),
]


def normalize_user_input(text: str) -> NormalizedInput:
    """
    Detect English, Hinglish, or regional Indian language phrases and normalize
    them into structured English intent hints while preserving reply language.
    """
    raw = text.strip()
    lower = raw.lower()
    tokens = set(re.findall(r"[a-zA-Z]+", lower))

    detected_lang = "en"
    if tokens & _TELUGU_MARKERS:
        detected_lang = "telugu_roman"
    elif tokens & _HINGLISH_MARKERS:
        detected_lang = "hinglish"

    normalized = lower
    for pattern, repl in _PHRASE_REPLACEMENTS:
        normalized = re.sub(pattern, repl, normalized)
    normalized = re.sub(r"\s+", " ", normalized).strip()

    # Spice hints
    spice_hint: str | None = None
    if any(p in lower for p in ("less spicy", "kam teekha", "mild", "not spicy", "no spice")):
        spice_hint = "low"
    elif any(p in lower for p in ("extra spicy", "very spicy", "bahut teekha")):
        spice_hint = "high"
    elif any(p in lower for p in ("spicy", "teekha", "masala")):
        spice_hint = "medium" if "konchem" in tokens else "high"

    # Price cap hints (e.g., "under 250", "below ₹300", "max 400")
    max_price_hint: float | None = None
    price_match = re.search(
        r"\b(?:under|below|less\s+than|max|within|upto|up\s+to)\s*(?:₹|rs\.?|inr)?\s*(\d+(?:\.\d+)?)\b",
        lower,
    )
    if price_match:
        max_price_hint = float(price_match.group(1))

    # Quantity hints (exclude numbers that are part of a price cap like "under 250" or IDs like R001/D0001)
    quantity_hint: int | None = None
    qty_scan = re.sub(
        r"\b(?:under|below|less\s+than|max|within|upto|up\s+to)\s*(?:₹|rs\.?|inr)?\s*\d+(?:\.\d+)?\b",
        "",
        lower,
    )
    qty_scan = re.sub(r"\b[rd]\d{3,4}\b", "", qty_scan)
    digit_match = re.search(r"\b(\d+)\b", qty_scan)
    if digit_match:
        val = int(digit_match.group(1))
        if 1 <= val <= 20:
            quantity_hint = val
    if quantity_hint is None:
        for word, num in _NUMBER_WORDS.items():
            if re.search(rf"\b{word}\b", qty_scan):
                quantity_hint = num
                break

    # Allergen mentions (additive safety hint: "allergy", "allergic", "avoid", "without", "no <allergen>")
    allergen_mentions: list[str] = []
    has_exclusion_cue = any(w in lower for w in ("allergy", "allergic", "avoid", "without"))
    for kw, canonical in _ALLERGEN_KEYWORDS.items():
        if has_exclusion_cue and re.search(rf"\b{kw}\b", lower):
            if canonical not in allergen_mentions:
                allergen_mentions.append(canonical)
        elif re.search(rf"\bno\s+{kw}\b", lower):
            if canonical not in allergen_mentions:
                allergen_mentions.append(canonical)

    # Diet mentions
    diet_mentions: list[str] = []
    if re.search(r"\bjain\b", lower):
        diet_mentions.append("jain")
    elif re.search(r"\bveg\b|\bvegetarian\b", lower):
        diet_mentions.append("veg")

    # Affirmative / negative
    affirmative_words = {"yes", "y", "yeah", "yep", "haan", "ha", "avunu", "ok", "okay", "confirm", "proceed", "place"}
    negative_words = {"no", "n", "nope", "nahi", "vaddu", "cancel", "stop", "abort"}

    is_affirmative = bool(tokens & affirmative_words) and not bool(tokens & negative_words)
    is_negative = bool(tokens & negative_words)

    # Intent action (specific edit/clear actions take priority over generic confirm)
    intent_action = "search"
    if re.search(
        r"\b(change|update|switch|set|edit)\b.*\b(diet|allergen|allergies|allergy|budget|profile)\b",
        lower,
    ):
        intent_action = "profile_redirect"
    elif (
        any(p in lower for p in ("remove everything", "clear cart", "clear my cart", "empty cart", "empty my cart", "remove all"))
        or (
            "order" not in lower
            and re.search(r"\b(clear|empty|remove|delete)\b.*\b(cart|everything|all|items?)\b", lower)
        )
    ):
        intent_action = "clear_cart"
    elif any(p in lower for p in ("make it", "change quantity", "update quantity")) or (
        quantity_hint is not None and any(w in lower for w in ("more", "instead", "set"))
    ):
        intent_action = "edit_quantity"
    elif any(w in lower for w in ("swap", "replace", "instead of", "change it to", "something less spicy")):
        intent_action = "swap"
    elif len(tokens) <= 3 and is_affirmative:
        intent_action = "confirm"
    elif any(w in lower for w in ("cancel that", "cancel order", "cancel my order")) or (len(tokens) <= 2 and is_negative):
        intent_action = "cancel"
    elif any(w in lower for w in ("track", "status", "where is my order")):
        intent_action = "track"
    elif any(w in lower for w in ("view cart", "show cart", "my cart", "what is in my cart")):
        intent_action = "view_cart"
    elif any(w in lower for w in ("checkout", "place order", "preview order", "confirm order")):
        intent_action = "confirm" if is_affirmative else "order"
    elif any(w in lower for w in ("order", "add", "buy", "get me", "cheyi", "plate", "want", "chahiye", "pina", "peena", "drink")):
        intent_action = "order"

    return NormalizedInput(
        original_text=raw,
        normalized_text=normalized,
        detected_language=detected_lang,
        reply_language=detected_lang,
        spice_hint=spice_hint,
        quantity_hint=quantity_hint,
        max_price_hint=max_price_hint,
        allergen_mentions=allergen_mentions,
        diet_mentions=diet_mentions,
        is_affirmative=is_affirmative,
        is_negative=is_negative,
        intent_action=intent_action,
    )
