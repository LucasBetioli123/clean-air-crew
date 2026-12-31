import pytest

from clean_air.rules import judge_air, judge_weather, verdict


@pytest.mark.parametrize("aqi,expected", [(100, "ok"), (101, "caution"), (150, "caution"), (151, "avoid")])
def test_air_limits(aqi, expected):
    assert judge_air(aqi)["level"] == expected


def test_weather_reports_only_the_worst_reason():
    assert judge_weather(41, 9, 0) == {"level": "avoid", "reason": "it feels like 41 °C"}


def test_all_clear():
    opinions = {"air": judge_air(30), "weather": judge_weather(24, 2, 0)}
    assert verdict(opinions) == ("OK", "air quality index is 30; it feels like 24 °C, UV index is 2, rain is 0.0 mm", [])


def test_worst_opinion_wins():
    result, reasons, missing = verdict({"air": judge_air(180), "weather": judge_weather(24, 2, 0)})
    assert result == "AVOID" and "air quality index is 180" in reasons and missing == []


def test_missing_opinion_is_never_ok():
    result, _, missing = verdict({"air": judge_air(30), "weather": None})
    assert result == "UNKNOWN" and missing == ["weather"]


def test_known_risk_is_not_hidden_by_a_missing_opinion():
    result, _, missing = verdict({"air": judge_air(180), "weather": None})
    assert result == "AVOID" and missing == ["weather"]
