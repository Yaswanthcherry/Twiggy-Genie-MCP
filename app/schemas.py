from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


# --- Auth & Eval ---
class SignupRequest(BaseModel):
    email: str
    password: str = Field(min_length=4)
    city: str | None = None
    diet: str | None = None
    allergens: list[str] = Field(default_factory=list)
    default_budget: float | None = None


class LoginRequest(BaseModel):
    email: str
    password: str


class TokenResponse(BaseModel):
    token: str
    token_type: str = "bearer"
    user_id: str | None = None


class EvalTokenRequest(BaseModel):
    diet: str | None = None
    allergens: list[str] = Field(default_factory=list)
    city: str | None = None
    budget: float | None = None


class EvalTokenResponse(BaseModel):
    token: str


class AddressCreate(BaseModel):
    label: str
    lat: float
    lng: float
    is_default: bool = False


class AddressOut(BaseModel):
    id: str
    label: str
    lat: float
    lng: float
    is_default: bool

    model_config = {"from_attributes": True}


class UserProfileUpdate(BaseModel):
    city: str | None = None
    address: str | None = None
    diet: str | None = None
    allergens: list[str] | None = None
    default_budget: float | None = None
    spice_pref: int | None = None
    texture_pref: str | None = None


class UserProfileOut(BaseModel):
    user_id: str
    city: str | None = None
    address: str | None = None
    diet: str | None = None
    allergens: list[str] = Field(default_factory=list)
    default_budget: float | None = None
    spice_pref: int | None = None
    texture_pref: str | None = None
    favorite_restaurants: list[str] = Field(default_factory=list)

    model_config = {"from_attributes": True}


class UserProfileUpdate(BaseModel):
    city: str | None = None
    address: str | None = None
    diet: str | None = None
    allergens: list[str] | None = None
    default_budget: float | None = None
    spice_pref: int | None = None
    texture_pref: str | None = None


# --- Commerce ---
class DishOut(BaseModel):
    id: str
    restaurant_id: str
    name: str
    price: float
    diet_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    prep_time: int
    popularity_score: float
    is_available: bool

    model_config = {"from_attributes": True}


class UserProfileUpdate(BaseModel):
    city: str | None = None
    address: str | None = None
    diet: str | None = None
    allergens: list[str] | None = None
    default_budget: float | None = None
    spice_pref: int | None = None
    texture_pref: str | None = None


class RestaurantOut(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    description: str
    rating: float
    lat: float
    lng: float
    is_open: bool
    prep_time_base: int
    open_hours: str | None = None
    price_band: int | None = None
    eta_minutes: int | None = None

    model_config = {"from_attributes": True}


class UserProfileUpdate(BaseModel):
    city: str | None = None
    address: str | None = None
    diet: str | None = None
    allergens: list[str] | None = None
    default_budget: float | None = None
    spice_pref: int | None = None
    texture_pref: str | None = None


class RestaurantMenuOut(BaseModel):
    restaurant: RestaurantOut
    dishes: list[DishOut]


class CartItemAddRequest(BaseModel):
    restaurant_id: str
    dish_id: str
    quantity: int = Field(default=1, ge=1)


class CartItemUpdateRequest(BaseModel):
    quantity: int = Field(ge=0)


class CartItemOut(BaseModel):
    id: str
    dish_id: str
    dish_name: str
    quantity: int
    unit_price: float
    line_total: float


class CartOut(BaseModel):
    id: str
    user_id: str
    restaurant_id: str | None = None
    version: int
    updated_at: datetime
    items: list[CartItemOut]
    total_amount: float


class OrderCreateRequest(BaseModel):
    lat: float | None = None
    lng: float | None = None
    confirmation_id: str | None = None


class OrderItemOut(BaseModel):
    id: str
    dish_id: str
    dish_name_snapshot: str
    unit_price_snapshot: float
    quantity: int

    model_config = {"from_attributes": True}


class UserProfileUpdate(BaseModel):
    city: str | None = None
    address: str | None = None
    diet: str | None = None
    allergens: list[str] | None = None
    default_budget: float | None = None
    spice_pref: int | None = None
    texture_pref: str | None = None


class OrderStatusEventOut(BaseModel):
    id: str
    status: str
    timestamp: datetime

    model_config = {"from_attributes": True}


class UserProfileUpdate(BaseModel):
    city: str | None = None
    address: str | None = None
    diet: str | None = None
    allergens: list[str] | None = None
    default_budget: float | None = None
    spice_pref: int | None = None
    texture_pref: str | None = None


class OrderOut(BaseModel):
    id: str
    user_id: str
    restaurant_id: str
    total_amount: float
    eta_minutes: int
    status: str
    created_at: datetime
    items: list[OrderItemOut] = Field(default_factory=list)
    status_events: list[OrderStatusEventOut] = Field(default_factory=list)

    model_config = {"from_attributes": True}


class UserProfileUpdate(BaseModel):
    city: str | None = None
    address: str | None = None
    diet: str | None = None
    allergens: list[str] | None = None
    default_budget: float | None = None
    spice_pref: int | None = None
    texture_pref: str | None = None
