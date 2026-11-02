"""Accident risk indicator for Foreli.

A transparent, rule-based indicator that estimates a relative commuting/travel
risk level for the next day based on the user's profile (commute mode, distance,
work type) and the forecasted weather.

IMPORTANT: This is NOT professional safety, medical, or insurance advice. It is
a simple heuristic for personal awareness only. Values are relative (low /
medium / high) and are never presented as absolute probabilities of an accident.
"""
from typing import Optional

from .weather import fetch_forecast, WeatherNotConfigured, WeatherError


def compute_accident_risk(profile: dict, city: Optional[str] = None) -> dict:
    """Compute a relative accident risk indicator.

    Parameters
    ----------
    profile : dict
        User profile fields: commute_mode, commute_minutes, work_type, etc.
    city : str | None
        City name for weather lookup. If None or weather unavailable, risk is
        computed from profile factors alone.

    Returns
    -------
    dict with keys:
        level: "low" | "medium" | "high"
        score: 0-100 relative score
        factors: list of human-readable factor strings
        weather: weather summary dict or None
        note: disclaimer string
    """
    factors = []
    score = 0

    # --- Profile-based factors ---
    commute_mode = (profile.get("commute_mode") or "none").lower()
    commute_minutes = profile.get("commute_minutes") or 0
    work_type = (profile.get("work_type") or "").lower()

    if commute_mode == "none":
        factors.append("No regular commute")
    elif commute_mode in ("walk", "bike"):
        score += 15
        factors.append(f"{commute_mode} commute (exposed to traffic/weather)")
    elif commute_mode == "drive":
        score += 10
        factors.append("Driving commute")
    elif commute_mode == "transit":
        score += 5
        factors.append("Public transit commute")

    if commute_minutes:
        if commute_minutes >= 45:
            score += 15
            factors.append(f"Long commute ({commute_minutes} min one way)")
        elif commute_minutes >= 20:
            score += 8
            factors.append(f"Moderate commute ({commute_minutes} min one way)")

    if work_type in ("field", "student"):
        score += 10
        factors.append(f"{work_type} work (variable schedule/locations)")
    elif work_type == "office":
        factors.append("Office-based work")

    # --- Weather-based factors ---
    weather_summary = None
    if city:
        try:
            forecast = fetch_forecast(city)
            if forecast and forecast.get("tomorrow"):
                t = forecast["tomorrow"]
                weather_summary = {
                    "date": t["date"],
                    "description": t["description"],
                    "temp_min": t["temp_min"],
                    "temp_max": t["temp_max"],
                    "pop": t["pop"],
                    "icon": t["icon"],
                    "units": forecast.get("units", "metric"),
                }
                desc = (t["description"] or "").lower()
                if any(k in desc for k in ("rain", "drizzle", "shower")):
                    score += 20
                    factors.append(f"Rain expected tomorrow ({t['pop']}% chance)")
                if any(k in desc for k in ("snow", "sleet")):
                    score += 25
                    factors.append(f"Snow/sleet expected tomorrow ({t['pop']}% chance)")
                if "clear" in desc:
                    factors.append("Clear weather expected")
        except (WeatherNotConfigured, WeatherError):
            weather_summary = None  # gracefully degraded

    # --- Normalize to level ---
    if score >= 50:
        level = "high"
    elif score >= 25:
        level = "medium"
    else:
        level = "low"

    return {
        "level": level,
        "score": min(score, 100),
        "factors": factors if factors else ["No significant risk factors detected"],
        "weather": weather_summary,
        "note": (
            "This is a simple heuristic for personal awareness only — not "
            "professional safety, medical, or insurance advice. Always follow "
            "local traffic laws and drive according to conditions."
        ),
    }
