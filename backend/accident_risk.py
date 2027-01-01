"""Accident risk indicator for Foreli.

A transparent, rule-based indicator that estimates a relative commuting/travel
risk level for the next day based on the user's profile (commute mode, distance,
work type) and the forecasted weather.

IMPORTANT: This is NOT professional safety, medical, or insurance advice. It is
a simple heuristic for personal awareness only. Values are relative (low /
medium / high) and are never presented as absolute probabilities of an accident.
"""
from typing import Optional

from .weather import fetch_forecast, weather_status, WeatherError


def compute_accident_risk(profile: dict, city: Optional[str] = None) -> dict:
    """Return a relative indicator only when the commute is known."""
    mode = (profile.get("commute_mode") or "").lower()
    minutes = profile.get("commute_minutes")
    work = profile.get("work_type")
    weather = None
    weather_note = "Set your city to see the forecast."
    if not weather_status()["configured"]:
        weather_note = "Weather is disabled."
    elif city:
        weather_note = "No forecast found. Try a city and country code, such as Noida, IN."
        try:
            forecast = fetch_forecast(city)
            if forecast and forecast.get("tomorrow"):
                weather_note = None
                weather = {
                    "source": forecast.get("source"),
                    "outlook": [day for day in forecast.get("daily", [])
                                if day["date"] >= forecast["tomorrow"]["date"]][:5],
                    **forecast["tomorrow"], "city": forecast.get("city", city),
                    "country": forecast.get("country"), "units": forecast.get("units", "metric"),
                }
        except WeatherError:
            weather_note = "Forecast temporarily unavailable. Try again later."

    weights = {"walk": 15, "bike": 15, "drive": 10, "transit": 5}
    if mode not in weights:
        skipped = mode == "none"
        return {
            "level": "not applicable" if skipped else "insufficient data",
            "score": None, "weather": weather, "weather_note": weather_note,
            "factors": ["No regular commute" if skipped else "Commute mode is missing"],
            "note": "Update your commute details to get a relative travel indicator.",
        }

    score = weights[mode]
    factors = [f"Commute mode: {mode}"]
    if minutes is None:
        factors.append("Commute duration unknown")
    elif minutes >= 20:
        score += 15 if minutes >= 45 else 8
        factors.append(f"{minutes} minutes each way")
    if work in ("field", "student"):
        score += 10
        factors.append(f"Work type: {work}")
    if weather is None:
        factors.append("Profile only. No forecast available.")
    else:
        conditions = set(weather.get("conditions", []))
        if "snow" in conditions:
            score += 25
            factors.append("Snow or sleet in the forecast")
        elif conditions.intersection({"rain", "drizzle", "thunderstorm"}):
            score += 20
            factors.append("Rain, drizzle or storms in the forecast")

    return {
        "level": "high" if score >= 50 else "medium" if score >= 25 else "low",
        "score": score, "factors": factors, "weather": weather, "weather_note": weather_note,
        "note": "Relative planning indicator only. This score is not an accident probability or safety advice.",
    }
