"""City forecast and provider status."""
from fastapi import APIRouter, Depends, HTTPException, Query

from .. import schemas
from ..auth import get_current_user
from ..weather import fetch_forecast, weather_status, WeatherError

router = APIRouter(prefix="/weather", tags=["weather"])


@router.get("/status", response_model=schemas.WeatherOut)
def status():
    return weather_status()


@router.get("/forecast", response_model=schemas.WeatherOut)
def forecast(city: str = Query(min_length=2, max_length=100), user=Depends(get_current_user)):
    try:
        data = fetch_forecast(city)
    except WeatherError:
        raise HTTPException(status_code=502, detail="Weather service unavailable")
    if data is None:
        return {**weather_status(), "city": city, "note": "Check the city name or weather settings."}
    return {"configured": True, **data}
