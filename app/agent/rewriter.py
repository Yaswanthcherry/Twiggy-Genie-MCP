from __future__ import annotations

from pydantic import BaseModel, Field

from app.agent.language_normalizer import NormalizedInput
from app.models import Order, UserProfile


class HardConstraints(BaseModel):
    diet: str | None = None
    allergens: list[str] = Field(default_factory=list)
    city: str | None = None
    default_budget: float | None = None


class SoftPreferences(BaseModel):
    spice_pref: int | None = None
    texture_pref: str | None = None
    favorite_restaurants: list[str] = Field(default_factory=list)
    past_dish_names: list[str] = Field(default_factory=list)
    past_restaurant_ids: list[str] = Field(default_factory=list)


class RewrittenPrompt(BaseModel):
    user_id: str
    normalized_query: str
    hard_constraints: HardConstraints
    soft_preferences: SoftPreferences
    system_instruction_summary: str


_DIET_STRICTNESS = {
    "jain": 4,
    "veg": 3,
    "eggetarian": 2,
    "egg": 2,
    "nonveg": 1,
}


def rewrite_with_context(
    user_id: str,
    normalized: NormalizedInput,
    profile: UserProfile | None,
    past_orders: list[Order] | None = None,
) -> RewrittenPrompt:
    """
    Deterministic Context-Aware Prompt Rewriter.
    Attaches authenticated user's hard constraints (diet, allergens, city, default_budget)
    and soft preferences. NEVER removes or weakens any hard constraint.
    """
    # Hard constraints: start from profile (authoritative), only tighten—never weaken
    profile_diet = profile.diet.strip().lower() if (profile and profile.diet) else None
    effective_diet = profile_diet
    for mentioned in normalized.diet_mentions:
        m = mentioned.lower()
        if effective_diet is None:
            effective_diet = m
        elif _DIET_STRICTNESS.get(m, 0) > _DIET_STRICTNESS.get(effective_diet, 0):
            effective_diet = m

    merged_allergens: list[str] = []
    for a in (profile.allergens if profile and profile.allergens else []):
        norm = a.strip().lower()
        if norm and norm not in merged_allergens:
            merged_allergens.append(norm)
    for a in normalized.allergen_mentions:
        norm = a.strip().lower()
        if norm and norm not in merged_allergens:
            merged_allergens.append(norm)

    effective_budget = profile.default_budget if profile else None
    if normalized.max_price_hint is not None:
        if effective_budget is None:
            effective_budget = normalized.max_price_hint
        else:
            effective_budget = min(float(effective_budget), float(normalized.max_price_hint))

    hard = HardConstraints(
        diet=effective_diet,
        allergens=merged_allergens,
        city=profile.city if profile else None,
        default_budget=effective_budget,
    )

    # Soft preferences
    past_dishes: list[str] = []
    past_rests: list[str] = []
    for order in (past_orders or []):
        if order.restaurant_id not in past_rests:
            past_rests.append(order.restaurant_id)
        for item in getattr(order, "items", []) or []:
            if item.dish_name_snapshot not in past_dishes:
                past_dishes.append(item.dish_name_snapshot)

    spice_pref = profile.spice_pref if profile else None
    if normalized.spice_hint == "low":
        spice_pref = 1
    elif normalized.spice_hint == "medium" and spice_pref is None:
        spice_pref = 3
    elif normalized.spice_hint == "high" and spice_pref is None:
        spice_pref = 4

    soft = SoftPreferences(
        spice_pref=spice_pref,
        texture_pref=profile.texture_pref if profile else None,
        favorite_restaurants=list(profile.favorite_restaurants or []) if profile else [],
        past_dish_names=past_dishes,
        past_restaurant_ids=past_rests,
    )

    summary_parts = [f"query='{normalized.normalized_text}'"]
    if hard.diet:
        summary_parts.append(f"diet={hard.diet}")
    if hard.allergens:
        summary_parts.append(f"exclude_allergens={hard.allergens}")
    if hard.city:
        summary_parts.append(f"city={hard.city}")
    if hard.default_budget is not None:
        summary_parts.append(f"budget<=₹{hard.default_budget:.0f}")

    return RewrittenPrompt(
        user_id=user_id,
        normalized_query=normalized.normalized_text,
        hard_constraints=hard,
        soft_preferences=soft,
        system_instruction_summary="; ".join(summary_parts),
    )
