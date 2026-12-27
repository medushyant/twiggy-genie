"""Meal suggestions use only public city centres, never a delivery address."""

import asyncio
import time
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

import httpx

from catalogue import CENTRES

_cache = {}
_locks = {}


async def open_meteo(client, lat, lng):
    response = await client.get(
        "https://api.open-meteo.com/v1/forecast",
        params={
            "latitude": lat,
            "longitude": lng,
            "current": "temperature_2m,weather_code",
        },
    )
    response.raise_for_status()
    now = response.json()["current"]
    return round(float(now["temperature_2m"])), int(now["weather_code"]) >= 51, 900


async def met_norway(client, lat, lng):
    response = await client.get(
        "https://api.met.no/weatherapi/locationforecast/2.0/compact",
        params={"lat": lat, "lon": lng},
    )
    response.raise_for_status()
    rows = response.json()["properties"]["timeseries"]
    now = datetime.now(UTC)
    # Forecast timelines can start several hours before the request.
    slot = max(
        (r for r in rows if datetime.fromisoformat(r["time"]) <= now),
        key=lambda r: r["time"],
    )
    if (now - datetime.fromisoformat(slot["time"])).total_seconds() > 7200:
        raise ValueError("Stale hourly forecast")
    data = slot["data"]
    temp = round(float(data["instant"]["details"]["air_temperature"]))
    wet = float(data["next_1_hours"]["details"]["precipitation_amount"]) > 0
    expires = response.headers.get("Expires")
    ttl = (
        max(1800, parsedate_to_datetime(expires).timestamp() - time.time())
        if expires
        else 3600
    )
    return temp, wet, ttl


async def conditions(city):
    async with _locks.setdefault(city, asyncio.Lock()):
        expires, value = _cache.get(city, (0, None))
        if expires > time.monotonic():
            return value
        headers = {
            "User-Agent": "TwiggyGenie/1.0 (https://github.com/medushyant/twiggy-genie)"
        }
        async with httpx.AsyncClient(timeout=3, headers=headers) as client:
            for source, provider in (
                ("open_meteo", open_meteo),
                ("met_norway", met_norway),
            ):
                try:
                    async with asyncio.timeout(3.5):
                        temp, wet, ttl = await provider(client, *CENTRES[city])
                except (
                    TimeoutError,
                    httpx.HTTPError,
                    ValueError,
                    KeyError,
                    TypeError,
                    OverflowError,
                    IndexError,
                ):
                    continue
                kind = (
                    "Rain"
                    if wet
                    else "Hot"
                    if temp >= 30
                    else "Cool"
                    if temp <= 20
                    else "Mild"
                )
                value = (kind, temp, source)
                _cache[city] = (time.monotonic() + ttl, value)
                return value
        _cache[city] = (time.monotonic() + 120, None)
        return None


def shortlist(hour, weather, options):
    if hour < 11:
        meal, terms = "Breakfast", ["idli", "dosa", "upma", "paratha"]
    elif hour < 15:
        meal, terms = "Lunch", ["thali", "rice", "biryani", "dal"]
    elif hour < 18:
        meal, terms = "Afternoon snack", ["pav", "chaat", "bhel", "tikka"]
    elif hour < 22:
        meal, terms = "Dinner", ["paneer", "dal", "biryani", "noodles"]
    else:
        meal, terms = "Late bite", ["khichdi", "dosa", "salad", "rice"]
    climate = {
        "Hot": ["salad", "fruit", "bhel", "chaat"],
        "Rain": ["bhaji", "vada", "paratha", "noodles"],
        "Cool": ["khichdi", "dal", "sambar", "paratha"],
    }.get(weather[0] if weather else "", [])

    def rank(i):
        name = i["name"].lower()
        return (
            3 * any(t in name for t in climate) + 2 * any(t in name for t in terms),
            i["rating"],
            -i["eta_minutes"],
            -i["price"],
        )

    caption = f"{meal} in {{city}}"
    if weather:
        caption += f" · {weather[0]} · {weather[1]}°C"
    else:
        caption += " · weather unavailable"
    return caption, max(options, key=rank)


async def recommend(city, options):
    weather = await conditions(city)
    hour = datetime.now(ZoneInfo("Asia/Kolkata")).hour
    title, dish = shortlist(hour, weather, options)
    if weather and weather[2] == "met_norway":
        title += " (MET Norway forecast)"
    return title.format(city=city), dish
