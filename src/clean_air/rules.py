"""Safety decisions. Plain code only: no model ever sets a level or a verdict."""

LEVELS = ["ok", "caution", "avoid"]


def level(value, caution, avoid):
    return "avoid" if value >= avoid else "caution" if value >= caution else "ok"


def judge_air(aqi):
    # US EPA scale: above 100 is unhealthy for sensitive groups, above 150 for everyone.
    return {"level": level(aqi, 101, 151), "reason": f"air quality index is {aqi:.0f}"}


def judge_weather(feels_like, uv, rain):
    # Heat: US National Weather Service heat index bands. UV: WHO index, 8 is very high, 11 is extreme.
    checks = [
        (level(feels_like, 32, 40), f"it feels like {feels_like:.0f} °C"),
        (level(uv, 8, 11), f"UV index is {uv:.0f}"),
        ("caution" if rain > 0 else "ok", f"rain is {rain:.1f} mm"),
    ]
    worst = max((c[0] for c in checks), key=LEVELS.index)
    return {"level": worst, "reason": ", ".join(text for lvl, text in checks if lvl == worst)}


def verdict(opinions):
    """opinions: {agent name: opinion dict or None}. A missing opinion is never 'ok'."""
    received = {name: o for name, o in opinions.items() if o}
    missing = [name for name, o in opinions.items() if o is None]
    worst = max((o["level"] for o in received.values()), key=LEVELS.index, default=None)
    reasons = "; ".join(o["reason"] for o in received.values())
    if missing and worst in (None, "ok"):
        result = "UNKNOWN"
    else:
        result = worst.upper()
    return result, reasons, missing
