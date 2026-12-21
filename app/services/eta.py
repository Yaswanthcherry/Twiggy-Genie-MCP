from __future__ import annotations

import math

CITY_CENTER_COORDS: dict[str, tuple[float, float]] = {
    "bengaluru": (12.9716, 77.5946),
    "bangalore": (12.9716, 77.5946),
    "mumbai": (19.0760, 72.8777),
    "delhi": (28.6139, 77.2090),
    "hyderabad": (17.3850, 78.4867),
    "chennai": (13.0827, 80.2707),
    "pune": (18.5204, 73.8567),
}


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Compute great-circle distance in kilometers between two lat/lng points."""
    r = 6371.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lng2 - lng1)

    a = (
        math.sin(d_phi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    )
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return r * c


def resolve_user_coords(
    user_lat: float | None,
    user_lng: float | None,
    user_city: str | None = None,
    fallback_city: str | None = None,
) -> tuple[float, float] | None:
    """Return explicit coordinates if provided, else city-center fallback coordinates."""
    if user_lat is not None and user_lng is not None:
        return (user_lat, user_lng)

    for city in (user_city, fallback_city):
        if city:
            coords = CITY_CENTER_COORDS.get(city.strip().lower())
            if coords is not None:
                return coords
    return None


def calculate_eta_minutes(
    prep_time: int,
    rest_lat: float,
    rest_lng: float,
    user_lat: float | None = None,
    user_lng: float | None = None,
    user_city: str | None = None,
    rest_city: str | None = None,
) -> int:
    """
    Calculate ETA = prep_time + distance-based travel minutes.
    Uses city-center fallback coordinates when user has no lat/lng.
    """
    coords = resolve_user_coords(user_lat, user_lng, user_city=user_city, fallback_city=rest_city)
    if coords is None:
        travel_minutes = 10
    else:
        dist_km = haversine_km(rest_lat, rest_lng, coords[0], coords[1])
        # ~20 km/h urban delivery speed (3 min/km), minimum 5 min travel
        travel_minutes = max(5, round(dist_km * 3.0))

    return int(prep_time) + travel_minutes
