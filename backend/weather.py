"""Weather service for Foreli.

Uses OpenWeatherMap 5-day forecast API to fetch the daily forecast for a user's city.
If no API key is configured, all calls return a "not configured" result instead
of fabricating weather data.
"""
import os
import json
import urllib.request
import urllib.parse
from datetime import datetime, timedelta, timezone

API_BASE = "https://api.openweathermap.org/data/2.5/forecast"


class WeatherNotConfigured(Exception):
    """No OpenWeatherMap API key configured."""


class WeatherError(Exception):
    """Weather service error."""


def _api_key() -> str | None:
    return os.environ.get("FORELI_WEATHER_API_KEY", "").strip() or None


def fetch_forecast(city: str, units: str = "metric") -> dict | None:
    """Return the 5-day / 3-hour forecast for a city, or None if unavailable.

    Returns a dict with:
      - city, country
      - units ("metric" or "imperial")
      - daily: list of {date, temp_min, temp_max, description, icon, pop} for each day
      - tomorrow: the summary for the next city-local date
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
    except (ValueError, OSError) as exc:
        raise WeatherError(f"Weather request failed: {exc}") from exc

    try:
        return summarize_forecast(data, city, units)
    except (KeyError, AttributeError, TypeError, ValueError, OverflowError, OSError) as exc:
        raise WeatherError("Invalid forecast data") from exc


def summarize_forecast(data, city, units="metric", *, now=None):
    """Bucket UTC intervals into dates at the offset reported for this city."""
    if str(data.get("cod")) != "200":
        return None

    city_name = data.get("city", {}).get("name", city)
    country = data.get("city", {}).get("country", "")

    zone = timezone(timedelta(seconds=int(data["city"]["timezone"])))
    today = (now or datetime.now(timezone.utc)).astimezone(zone).date()
    by_date = {}
    for entry in data.get("list", []):
        if "dt" in entry:
            instant = datetime.fromtimestamp(entry["dt"], timezone.utc)
        else:
            instant = datetime.fromisoformat(entry["dt_txt"])
            if instant.tzinfo is None:
                instant = instant.replace(tzinfo=timezone.utc)
        local = instant.astimezone(zone)
        if local.date() >= today:
            by_date.setdefault(local.date(), []).append((local, entry))

    daily = []
    for date, periods in sorted(by_date.items()):
        # A clear midday interval should not hide rain on the morning commute.
        def condition(entry):
            weather = entry["weather"][0]
            group = int(weather.get("id", 0)) // 100
            return {2: "thunderstorm", 3: "drizzle", 5: "rain", 6: "snow"}.get(group, "")

        def priority(period):
            instant, entry = period
            return (bool(condition(entry)), entry.get("pop", 0), -abs(instant.hour - 12))

        sample = max(periods, key=priority)[1]["weather"][0]
        entries = [entry for _, entry in periods]
        daily.append({
            "date": date.isoformat(), "weekday": date.strftime("%a"),
            "temp_min": round(min(e["main"].get("temp_min", e["main"]["temp"]) for e in entries), 1),
            "temp_max": round(max(e["main"].get("temp_max", e["main"]["temp"]) for e in entries), 1),
            "description": sample.get("description", ""), "icon": sample.get("icon", ""),
            "pop": round(max(e.get("pop", 0) for e in entries) * 100),
            "conditions": sorted({condition(e) for e in entries if condition(e)}),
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
