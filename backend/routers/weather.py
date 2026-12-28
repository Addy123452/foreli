"""Weather endpoints for Foreli.

Requires FORELI_WEATHER_API_KEY (OpenWeatherMap) to be set on the backend.
Without it, endpoints report "not configured" instead of fabricating data.
Public endpoints — no authentication required.
"""
from fastapi import APIRouter, HTTPException

from .. import schemas
from ..weather import fetch_forecast, weather_status, WeatherError

router = APIRouter(prefix="/weather", tags=["weather"])


@router.get("/status", response_model=schemas.WeatherOut)
def status():
    """Report whether weather is configured."""
    st = weather_status()
    return {
        "configured": st["configured"],
        "city": None,
        "tomorrow": None,
        "note": st["note"],
    }


@router.get("/forecast", response_model=schemas.WeatherOut)
def forecast(city: str):
    """Return the forecast for a given city."""
    try:
        data = fetch_forecast(city)
    except WeatherError:
        raise HTTPException(status_code=502, detail="Weather service unavailable")
    if data is None:
        return {
            "configured": False,
            "city": city,
            "tomorrow": None,
            "note": "Weather not configured or city not found.",
        }
    return {
        "configured": True,
        "city": data.get("city"),
        "country": data.get("country"),
        "tomorrow": data.get("tomorrow"),
        "note": None,
    }
