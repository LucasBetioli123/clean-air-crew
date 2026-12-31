"""Open-Meteo data for the specialist agents. No model here."""
import httpx

from clean_air.rules import judge_air, judge_weather

TIMEOUT = 8


async def get_json(url, **params):
    async with httpx.AsyncClient(timeout=TIMEOUT) as http:
        response = await http.get(url, params=params)
        response.raise_for_status()
        return response.json()


async def geocode(city):
    found = (await get_json("https://geocoding-api.open-meteo.com/v1/search", name=city, count=1)).get("results")
    return {"name": found[0]["name"], "latitude": found[0]["latitude"], "longitude": found[0]["longitude"]} if found else None


async def check_air(place):
    data = await get_json("https://air-quality-api.open-meteo.com/v1/air-quality",
                          latitude=place["latitude"], longitude=place["longitude"], current="us_aqi")
    return judge_air(data["current"]["us_aqi"])


async def check_weather(place):
    data = await get_json("https://api.open-meteo.com/v1/forecast",
                          latitude=place["latitude"], longitude=place["longitude"],
                          current="apparent_temperature,uv_index,precipitation")
    now = data["current"]
    return judge_weather(now["apparent_temperature"], now["uv_index"], now["precipitation"])
