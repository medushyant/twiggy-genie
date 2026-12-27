"""Meal suggestions use only public city centres, never a delivery address."""

import asyncio
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx

from catalogue import CENTRES

_cache = {}
_locks = {}


async def conditions(city):
    async with _locks.setdefault(city, asyncio.Lock()):
        expires, value = _cache.get(city, (0, None))
        if expires > time.monotonic():
            return value
        lat, lng = CENTRES[city]
        try:
            async with httpx.AsyncClient(timeout=3) as client:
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
                temp, code = (
                    round(float(now["temperature_2m"])),
                    int(now["weather_code"]),
                )
                kind = (
                    "Rain"
                    if code >= 51
                    else "Hot"
                    if temp >= 30
                    else "Cool"
                    if temp <= 20
                    else "Mild"
                )
                value = (kind, temp)
        except (httpx.HTTPError, ValueError, KeyError, TypeError, OverflowError):
            value = None
        _cache[city] = (time.monotonic() + (900 if value else 120), value)
        return value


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
    return title.format(city=city), dish
