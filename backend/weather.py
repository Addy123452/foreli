"""City-local forecasts via Open-Meteo or a configured OpenWeather account."""
from functools import lru_cache
from math import isfinite
from time import time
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


def _openweather(city: str, units: str) -> dict | None:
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
        raise WeatherError("Weather service unavailable") from exc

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
        "source": "OpenWeather", "city": city_name,
        "country": country,
        "units": units,
        "daily": daily,
        "tomorrow": tomorrow_entry,
    }


def weather_status():
    if os.getenv("FORELI_WEATHER_ENABLED", "1").lower() in ("0", "no", "false"):
        return {"configured": False, "note": "Weather disabled."}
    return {"configured": True, "note": "OpenWeather" if _api_key() else "Open-Meteo"}


def _read_json(host, params):
    url = host + "?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=4) as response:
        return json.load(response)


def _condition(code):
    if code in (95, 96, 99):
        return "Thunderstorms", "11d", ["thunderstorm"]
    if code in (71, 73, 75, 77, 85, 86):
        return "Snow", "13d", ["snow"]
    if code in (51, 53, 55, 56, 57):
        return "Drizzle", "09d", ["drizzle"]
    if code in (61, 63, 65, 66, 67, 80, 81, 82):
        return "Rain", "10d", ["rain"]
    if code in (45, 48):
        return "Fog", "50d", []
    if code in (0, 1, 2, 3):
        return ("Clear", "Mainly clear", "Partly cloudy", "Overcast")[code], f"0{code + 1}d", []
    return "Conditions unknown", "", []


def _open_meteo(city, units):
    place, sep, country = city.rpartition(",")
    search = {"name": city, "count": 1, "language": "en"}
    if sep and len(country.strip()) == 2 and place.strip():
        search.update(name=place.strip(), countryCode=country.strip().upper())
    locations = _read_json("https://geocoding-api.open-meteo.com/v1/search", search).get("results")
    if not locations:
        return None
    location = locations[0]
    data = _read_json("https://api.open-meteo.com/v1/forecast", {
        "latitude": location["latitude"], "longitude": location["longitude"],
        "timezone": "auto", "forecast_days": 6,
        "temperature_unit": "fahrenheit" if units == "imperial" else "celsius",
        "daily": "weather_code,temperature_2m_min,temperature_2m_max,precipitation_probability_max",
    })
    daily = data["daily"]
    # The first date is today in the selected city, including DST changes.
    today = datetime.fromisoformat(daily["time"][0]).date()
    tomorrow = (today + timedelta(days=1)).isoformat()
    days = []
    for i, stamp in enumerate(daily["time"]):
        low, high = daily["temperature_2m_min"][i], daily["temperature_2m_max"][i]
        if low is None or high is None or not (isfinite(low) and isfinite(high)):
            continue
        desc, icon, conditions = _condition(daily["weather_code"][i])
        pop = daily["precipitation_probability_max"][i]
        days.append({
            "date": stamp, "weekday": datetime.fromisoformat(stamp).strftime("%a"),
            "temp_min": round(low, 1), "temp_max": round(high, 1),
            "pop": round(pop) if pop is not None and 0 <= pop <= 100 else None,
            "description": desc, "icon": icon, "conditions": conditions,
        })
    return {
        "city": location["name"], "country": location.get("country_code"),
        "source": "Open-Meteo", "units": units, "daily": days,
        "tomorrow": next((day for day in days if day["date"] == tomorrow), None),
    }


@lru_cache(maxsize=128)
def _cached(city, units, provider, interval):
    try:
        if provider == "OpenWeather":
            return _openweather(city, units)
        return _open_meteo(city, units)
    except (KeyError, IndexError, AttributeError, TypeError, ValueError, OverflowError, OSError) as exc:
        raise WeatherError("Forecast unavailable") from exc


def fetch_forecast(city: str, units: str = "metric") -> dict | None:
    status = weather_status()
    city = " ".join(city.split())
    if not status["configured"] or not city:
        return None
    return _cached(city, units, status["note"], int(time() // 600))
