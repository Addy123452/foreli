"""Weather service for Foreli.

Uses OpenWeatherMap One Call API to fetch the daily forecast for a user's city.
If no API key is configured, all calls return a "not configured" result instead
of fabricating weather data.
"""
import os
import json
import urllib.request
import urllib.error
import urllib.parse
from datetime import datetime, timedelta

API_BASE = "https://api.openweathermap.org/data/2.5/forecast"


class WeatherNotConfigured(Exception):
    """No OpenWeatherMap API key configured."""


class WeatherError(Exception):
    """Weather service error."""


def _api_key() -> str | None:
    return os.environ.get("FORELI_WEATHER_API_KEY")


def fetch_forecast(city: str, units: str = "metric") -> dict | None:
    """Return the 5-day / 3-hour forecast for a city, or None if unavailable.

    Returns a dict with:
      - city, country
      - units ("metric" or "imperial")
      - daily: list of {date, temp_min, temp_max, description, icon, pop} for each day
      - tomorrow: the first forecast entry for the next calendar day
    """
    key = _api_key()
    if not key:
        return None

    url = (
        f"{API_BASE}?q={urllib.parse.quote(city)}"
        f"&appid={key}&units={units}"
    )
    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError,
            OSError) as exc:
        raise WeatherError(f"Weather request failed: {exc}") from exc

    if data.get("cod") != "200":
        return None

    city_name = data.get("city", {}).get("name", city)
    country = data.get("city", {}).get("country", "")

    # Group forecasts by date.
    by_date: dict[str, list] = {}
    for entry in data.get("list", []):
        dt = datetime.fromisoformat(entry["dt_txt"].replace("Z", "+00:00"))
        date_key = dt.date().isoformat()
        by_date.setdefault(date_key, []).append(entry)

    today = datetime.now().date()
    daily = []
    for date_key in sorted(by_date.keys()):
        d = datetime.fromisoformat(date_key + "T00:00:00").date()
        if d < today:
            continue
        entries = by_date[date_key]
        temps = [e["main"]["temp"] for e in entries]
        pops = [e.get("pop", 0) for e in entries]
        # Use the most severe / representative weather condition.
        main_weather = entries[len(entries) // 2]["weather"][0]
        daily.append({
            "date": date_key,
            "weekday": d.strftime("%a"),
            "temp_min": round(min(temps), 1),
            "temp_max": round(max(temps), 1),
            "description": main_weather.get("description", ""),
            "icon": main_weather.get("icon", ""),
            "pop": round(max(pops) * 100),  # chance of precipitation %
        })

    tomorrow = (today + timedelta(days=1)).isoformat()
    tomorrow_entry = next((d for d in daily if d["date"] == tomorrow), None)

    return {
        "city": city_name,
        "country": country,
        "units": units,
        "daily": daily,
        "tomorrow": tomorrow_entry,
    }


def weather_status() -> dict:
    """Report whether weather is configured."""
    return {
        "configured": _api_key() is not None,
        "note": "Set FORELI_WEATHER_API_KEY to enable weather forecasts.",
    }
