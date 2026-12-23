import datetime
import json
import os
import urllib.request
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Oslo")
NOW = datetime.datetime.now(TZ)

# 1. Hent stoppesteds-ID automatisk fra Entur (Geocoder) hvis du ikke har fast ID
def find_stop_id(query):
    url = f"https://api.entur.io/geocoder/v1/autocomplete?text={urllib.parse.quote(query)}&categories=onstreetBus,railStation,tramStation&size=1"
    req = urllib.request.Request(url, headers={"ET-Client-Name": "min-infoskjerm-bergen"})
    with urllib.request.urlopen(req, timeout=15) as r:
        data = json.loads(r.read().decode())
        features = data.get("features", [])
        if features:
            return features[0]["properties"]["id"]
    return None

# 2. Hent neste avganger fra Entur Journey Planner (GraphQL)
def get_departures(stop_id, direction_filter=None, limit=4):
    if not stop_id:
        return []
    query = """
    query($id: String!) {
      stopPlace(id: $id) {
        name
        estimatedCalls(timeRange: 7200, numberOfDepartures: 20) {
          expectedDepartureTime
          destinationDisplay { frontText }
          serviceJourney {
            journeyPattern {
              line { publicCode transportMode }
            }
          }
        }
      }
    }
    """
    payload = json.dumps({"query": query, "variables": {"id": stop_id}}).encode("utf-8")
    req = urllib.request.Request(
        "https://api.entur.io/journey-planner/v3/graphql",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "ET-Client-Name": "min-infoskjerm-bergen",
        },
    )
    results = []
    with urllib.request.urlopen(req, timeout=15) as r:
        data = json.loads(r.read().decode())
        calls = (data.get("data", {}).get("stopPlace") or {}).get("estimatedCalls", [])
        for c in calls:
            dest = (c.get("destinationDisplay") or {}).get("frontText", "")
            line = c["serviceJourney"]["journeyPattern"]["line"]["publicCode"]
            mode = c["serviceJourney"]["journeyPattern"]["line"]["transportMode"]
            if direction_filter and direction_filter.lower() not in dest.lower():
                continue
            dt = datetime.datetime.fromisoformat(c["expectedDepartureTime"]).astimezone(TZ)
            mins = max(0, int((dt - NOW).total_seconds() // 60))
            results.append({
                "line": line,
                "mode": mode,
                "dest": dest,
                "time": dt.strftime("%H:%M"),
                "mins": mins,
            })
            if len(results) >= limit:
                break
    return results

# 3. Hent værmelding fra Yr.no (MET API) for Nesttun/Skiparvik (60.317, 5.351)
def get_weather():
    url = "https://api.met.no/weatherapi/locationforecast/2.0/compact?lat=60.317&lon=5.351"
    req = urllib.request.Request(url, headers={"User-Agent": "MinInfoskjermBergen/1.0 github.com"})
    with urllib.request.urlopen(req, timeout=15) as r:
        data = json.loads(r.read().decode())
    ts = data["properties"]["timeseries"]
    cur = ts[0]["data"]["instant"]["details"]
    next_6h = ts[0]["data"].get("next_6_hours", {})
    symbol = next_6h.get("summary", {}).get("symbol_code", "cloudy")
    precip = next_6h.get("details", {}).get("precipitation_amount", 0)
    return {
        "temp": round(cur.get("air_temperature", 0)),
        "wind": round(cur.get("wind_speed", 0), 1),
        "precip": precip,
        "symbol": symbol,
    }

# 4. Generer eller les 5-dagers middagsmeny (oppdateres 1 gang per dag)
def get_dinner_menu():
    cache_file = "menu_cache.json"
    today_str = NOW.strftime("%Y-%m-%d")
    if os.path.exists(cache_file):
        try:
            with open(cache_file, "r", encoding="utf-8") as f:
                cache = json.load(f)
                if cache.get("date") == today_str and cache.get("days"):
                    return cache["days"]
        except (json.JSONDecodeError, OSError):
            pass

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return [
            {"dag": "Dag 1", "rett": "Sett inn GEMINI_API_KEY i GitHub Secrets", "beskrivelse": "Da genereres automatisk en fersk 5-dagers middagsmeny for to personer hver dag."}
        ]

    prompt = (
        "Lag et forslag til en variert og god middagsmeny for 2 personer for de neste 5 dagene "
        "(vanlige råvarer fra norsk dagligvarebutikk). "
        "Svar KUN med ren JSON i dette formatet uten markdown: "
        '[{"dag": "Onsdag", "rett": "Navn på rett", "beskrivelse": "Kort beskrivelse (max 10 ord)"}]'
    )
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"
    payload = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json"},
    }).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            resp = json.loads(r.read().decode())
            text = resp["candidates"][0]["content"]["parts"][0]["text"]
            days = json.loads(text)
            with open(cache_file, "w", encoding="utf-8") as f:
                json.dump({"date": today_str, "days": days}, f, ensure_ascii=False, indent=2)
            return days
    except Exception as e:
        return [{"dag": "Feil", "rett": "Kunne ikke hente meny", "beskrivelse": str(e)}]

def render_departures(items, fallback_text):
    if not items:
        return f'<div class="empty">{fallback_text}</div>'
    html = ""
    for d in items:
        badge = f'{d["mins"]} min' if d["mins"] > 0 else "Nå"
        html += f"""
        <div class="dep-row">
            <span class="line">{d['line']}</span>
            <span class="dest">{d['dest']}</span>
            <span class="time">{d['time']}</span>
            <span class="mins">{badge}</span>
        </div>"""
    return html

def main():
    import urllib.parse

    nesttun_id = find_stop_id("Nesttun terminal")
    skiparvik_id = find_stop_id("Skiparvik")

    bybane = get_departures(nesttun_id, direction_filter="Byparken", limit=4)
    if not bybane:
        bybane = get_departures(nesttun_id, direction_filter=None, limit=4)

    buss = get_departures(skiparvik_id, direction_filter="Nesttun", limit=4)
    if not buss:
        buss = get_departures(skiparvik_id, direction_filter=None, limit=4)

    weather = get_weather()
    menu = get_dinner_menu()

    menu_html = ""
    for m in menu[:5]:
        menu_html += f"""
        <div class="menu-card">
            <div class="menu-day">{m.get('dag', '')}</div>
            <div class="menu-title">{m.get('rett', '')}</div>
            <div class="menu-desc">{m.get('beskrivelse', '')}</div>
        </div>"""

    html = f"""<!DOCTYPE html>
<html lang="no">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <meta http-equiv="refresh" content="1800">
  <title>Infoskjerm Nesttun / Skiparvik</title>
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: #0f172a;
      color: #f8fafc;
      padding: 24px;
      min-height: 100vh;
      display: flex;
      flex-direction: column;
      gap: 20px;
    }}
    header {{
      display: flex;
      justify-content: space-between;
      align-items: baseline;
      border-bottom: 1px solid #334155;
      padding-bottom: 12px;
    }}
    header h1 {{ font-size: 1.6rem; font-weight: 600; color: #e2e8f0; }}
    .updated {{ font-size: 1rem; color: #94a3b8; }}
    .grid-top {{
      display: grid;
      grid-template-columns: 1fr 1fr 0.8fr;
      gap: 20px;
    }}
    .card {{
      background: #1e293b;
      border-radius: 16px;
      padding: 20px;
      box-shadow: 0 4px 12px rgba(0,0,0,0.25);
    }}
    .card h2 {{
      font-size: 1.15rem;
      color: #38bdf8;
      margin-bottom: 14px;
      text-transform: uppercase;
      letter-spacing: 0.05em;
    }}
    .dep-row {{
      display: grid;
      grid-template-columns: 44px 1fr 64px 74px;
      align-items: center;
      padding: 10px 0;
      border-bottom: 1px solid #334155;
      font-size: 1.1rem;
    }}
    .dep-row:last-child {{ border-bottom: none; }}
    .line {{
      background: #f59e0b;
      color: #0f172a;
      font-weight: 700;
      border-radius: 8px;
      text-align: center;
      padding: 3px 0;
      font-size: 0.95rem;
      margin-right: 8px;
    }}
    .dest {{ white-space: nowrap; overflow: hidden; text-overflow: ellipsis; padding-right: 8px; }}
    .time {{ color: #cbd5e1; text-align: right; }}
    .mins {{
      font-weight: 700;
      color: #4ade80;
      text-align: right;
    }}
    .weather-big {{ font-size: 3.5rem; font-weight: 700; color: #f8fafc; margin: 8px 0; }}
    .weather-sub {{ font-size: 1.1rem; color: #cbd5e1; line-height: 1.6; }}
    .menu-grid {{
      display: grid;
      grid-template-columns: repeat(5, 1fr);
      gap: 14px;
    }}
    .menu-card {{
      background: #0f172a;
      border: 1px solid #334155;
      border-radius: 12px;
      padding: 14px;
    }}
    .menu-day {{ font-size: 0.9rem; color: #38bdf8; font-weight: 600; margin-bottom: 6px; text-transform: uppercase; }}
    .menu-title {{ font-size: 1.05rem; font-weight: 700; margin-bottom: 6px; color: #f8fafc; }}
    .menu-desc {{ font-size: 0.9rem; color: #94a3b8; line-height: 1.4; }}
    .empty {{ color: #94a3b8; font-style: italic; }}
    @media (max-width: 900px) {{
      .grid-top {{ grid-template-columns: 1fr; }}
      .menu-grid {{ grid-template-columns: 1fr; }}
    }}
  </style>
</head>
<body>
  <header>
    <h1>Nesttun &amp; Skiparvik</h1>
    <div class="updated">Oppdatert {NOW.strftime("%d.%m.%Y kl. %H:%M")} (oppdateres hvert 30. min)</div>
  </header>

  <section class="grid-top">
    <div class="card">
      <h2>Bybanen · Nesttun → sentrum</h2>
      {render_departures(bybane, "Ingen avganger funnet akkurat nå.")}
    </div>
    <div class="card">
      <h2>Buss · Skiparvik → Nesttun</h2>
      {render_departures(buss, "Ingen avganger funnet akkurat nå.")}
    </div>
    <div class="card">
      <h2>Været i dag (Yr.no)</h2>
      <div class="weather-big">{weather['temp']}°C</div>
      <div class="weather-sub">
        Nedbør (6 t): <strong>{weather['precip']} mm</strong><br>
        Vind: <strong>{weather['wind']} m/s</strong><br>
        Forhold: <strong>{weather['symbol'].replace('_', ' ')}</strong>
      </div>
    </div>
  </section>

  <section class="card">
    <h2>Middagsmeny for 2 personer (neste 5 dager)</h2>
    <div class="menu-grid">
      {menu_html}
    </div>
  </section>
</body>
</html>
"""
    with open("index.html", "w", encoding="utf-8") as f:
        f.write(html)

if __name__ == "__main__":
    main()

