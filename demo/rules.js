// The rules of src/clean_air/rules.py, so the page can decide on live data. demo.test.js checks they agree with Python.
const LEVELS = ["ok", "caution", "avoid"];
const LIMITS = { aqi: [101, 151], feels: [32, 40], uv: [8, 11], rain: [Number.MIN_VALUE, Infinity] };
const FALLBACK = {
  OK: "Conditions look fine. Go ahead and take water with you.",
  CAUTION: "Take breaks and water. If you have a lung or heart condition, ask your doctor before going out.",
  AVOID: "Better to stay indoors or wait. If you must go out, keep it short and avoid strenuous effort.",
  UNKNOWN: "Not enough information to be sure. Check a local weather or air-quality service before going out.",
};

const level = (name, value) => value >= LIMITS[name][1] ? "avoid" : value >= LIMITS[name][0] ? "caution" : "ok";
const worstOf = levels => LEVELS[Math.max(...levels.map(l => LEVELS.indexOf(l)))];
// Python rounds a tie to the even number, toFixed rounds it up
const whole = v => Math.abs(v % 1) === 0.5 ? String(2 * Math.round(v / 2)) : v.toFixed(0);

const judgeAir = aqi => ({ level: level("aqi", aqi), reason: `air quality index is ${whole(aqi)}` });

function judgeWeather({ feels, uv, rain }) {
  const checks = [
    ["heat", level("feels", feels), `it feels like ${whole(feels)} °C`],
    ["uv", level("uv", uv), `UV index is ${whole(uv)}`],
    ["rain", level("rain", rain), `rain is ${rain} mm`],
  ];
  const worst = worstOf(checks.map(c => c[1])), kept = checks.filter(c => c[1] === worst);
  return { level: worst, reason: kept.map(c => c[2]).join(", "), key: worst === "ok" ? (feels < 10 ? "ok:cold" : "ok") : `${worst}:${kept.map(c => c[0]).join("+")}` };
}

/** readings: {aqi, feels, uv, rain}; off: {air, weather}, true when that agent does not answer */
function decide(readings, off = {}) {
  const known = (...names) => names.every(n => Number.isFinite(readings[n]));
  const opinions = {
    air: off.air || !known("aqi") ? null : judgeAir(readings.aqi),
    weather: off.weather || !known("feels", "uv", "rain") ? null : judgeWeather(readings),
  };
  const received = Object.values(opinions).filter(Boolean), missing = Object.keys(opinions).filter(n => !opinions[n]);
  const worst = received.length ? worstOf(received.map(o => o.level)) : null;
  return {
    opinions, missing, reasons: received.map(o => o.reason).join("; "),
    verdict: missing.length && (!worst || worst === "ok") ? "UNKNOWN" : worst.toUpperCase(),
    air: opinions.air?.level ?? "off", weather: opinions.weather?.key ?? "off", // which recorded run fits
  };
}

if (typeof module !== "undefined") module.exports = { decide, level, LIMITS, FALLBACK };
