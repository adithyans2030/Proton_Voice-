"""The only skills that use the internet, and only when asked: weather, web search, Wikipedia, music.

Certificates are always verified, requests carry a generic User-Agent (nothing personal), and every
call has a timeout so a slow network never freezes the assistant.
"""
from __future__ import annotations

import logging
import re
import urllib.parse

import requests

from proton.reply import Reply, confirm
from proton.skills.base import skill

log = logging.getLogger("proton.web")
UA = {"User-Agent": "ProtonVoiceAssistant/2.0 (local desktop assistant)"}
BROWSER_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                            "Chrome/130.0 Safari/537.36"}

WEATHER_CODES = {
    0: "clear skies", 1: "mostly clear skies", 2: "partly cloudy skies", 3: "overcast skies", 45: "fog", 48: "fog",
    51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 61: "light rain", 63: "rain", 65: "heavy rain",
    66: "freezing rain", 67: "freezing rain", 71: "light snow", 73: "snow", 75: "heavy snow", 77: "snow grains",
    80: "light showers", 81: "showers", 82: "heavy showers", 85: "snow showers", 86: "snow showers",
    95: "thunderstorms", 96: "thunderstorms with hail", 99: "thunderstorms with hail",
}


class Net:
    def get_json(self, url: str, params: dict | None = None) -> dict:
        r = requests.get(url, params=params, headers=UA, timeout=8)
        r.raise_for_status()
        return r.json()

    def get_text(self, url: str, params: dict | None = None, browser: bool = False) -> str:
        r = requests.get(url, params=params, headers=BROWSER_UA if browser else UA, timeout=8)
        r.raise_for_status()
        return r.text

    def post_json(self, url: str, data: dict) -> int:
        return requests.post(url, json=data, headers=UA, timeout=8).status_code

    def get_status(self, url: str) -> int:
        return requests.get(url, headers=UA, timeout=8).status_code


def _offline(exc: Exception) -> Reply:
    log.warning("network request failed: %s", exc)
    return Reply("I can't reach the internet right now.")


# ── Weather ──────────────────────────────────────────────────────────────────

@skill("weather.get")
def weather(s, intent):
    place = intent.slots.get("place") or s.settings.city
    day = intent.slots.get("day", "today")
    try:
        geo = s.net.get_json("https://geocoding-api.open-meteo.com/v1/search", {"name": place, "count": 1})
        if not geo.get("results"):
            return Reply(f"I couldn't find a place called {place}.")
        g = geo["results"][0]
        w = s.net.get_json("https://api.open-meteo.com/v1/forecast", {
            "latitude": g["latitude"], "longitude": g["longitude"], "timezone": "auto", "forecast_days": 2,
            "current": "temperature_2m,apparent_temperature,weather_code",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"})
    except requests.RequestException as exc:
        return _offline(exc)
    name = g.get("name", place)
    d = w["daily"]
    i = 1 if day == "tomorrow" else 0
    rain = d["precipitation_probability_max"][i]
    hi, lo = round(d["temperature_2m_max"][i]), round(d["temperature_2m_min"][i])
    if day == "tomorrow":
        text = (f"Tomorrow in {name}: {WEATHER_CODES.get(d['weather_code'][i], 'mixed weather')}, "
                f"a high of {hi} and a low of {lo} degrees.")
    else:
        c = w["current"]
        text = (f"It's {round(c['temperature_2m'])} degrees in {name} with "
                f"{WEATHER_CODES.get(c['weather_code'], 'mixed weather')}. Today's high is {hi}, low {lo}.")
    if rain is not None and rain >= 40:
        text += f" There's a {rain} percent chance of rain, so take an umbrella."
    elif rain is not None:
        text += " Rain is unlikely."
    return Reply(text)


# ── Search ───────────────────────────────────────────────────────────────────

def _first_sentences(text: str, n: int = 2, limit: int = 320) -> str:
    parts = re.split(r"(?<=[.!?])\s+", text.strip())
    out = " ".join(parts[:n])
    return out if len(out) <= limit else out[:limit].rsplit(" ", 1)[0] + "..."


@skill("search.wikipedia")
def wikipedia(s, intent):
    q = intent.slots.get("query")
    if not q:
        return Reply("What should I look up on Wikipedia?")
    try:
        found = s.net.get_json("https://en.wikipedia.org/w/api.php", {
            "action": "query", "list": "search", "srsearch": q, "srlimit": 1, "format": "json"})
        hits = found.get("query", {}).get("search", [])
        if not hits:
            return Reply(f"Wikipedia has nothing on {q}.")
        title = hits[0]["title"]
        page = s.net.get_json("https://en.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(title.replace(" ", "_")))
    except requests.RequestException as exc:
        return _offline(exc)
    return Reply(f"According to Wikipedia: {_first_sentences(page.get('extract', ''))}")


def ddg_results(html: str) -> list[dict]:
    """Title, url and snippet of each result on a DuckDuckGo HTML results page."""
    out = []
    for block in re.findall(r'<div class="result results_links.*?</div>\s*</div>', html, flags=re.S):
        link = re.search(r'class="result__a" href="([^"]+)"[^>]*>(.*?)</a>', block, flags=re.S)
        snip = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', block, flags=re.S)
        if not link:
            continue
        url = link.group(1)
        m = re.search(r"uddg=([^&]+)", url)
        if m:
            url = urllib.parse.unquote(m.group(1))
        if "duckduckgo.com/y.js" in url:   # ads
            continue
        strip = lambda h: re.sub(r"\s+", " ", re.sub(r"<.*?>", "", h)).replace("&#x27;", "'").replace("&amp;", "&").replace("&quot;", '"').strip()
        out.append({"title": strip(link.group(2)), "url": url, "snippet": strip(snip.group(1)) if snip else ""})
    return out


def _strip_html(h: str) -> str:
    import html as html_mod
    return re.sub(r"\s+", " ", html_mod.unescape(re.sub(r"<.*?>", "", h))).strip()


def search(net, q: str) -> list[dict]:
    """Web results as [{title, url, snippet}]. DuckDuckGo's page first; when it shows a robot check (it does
    for automated requests now and then), fall back to DuckDuckGo's Instant Answer API and Wikipedia search,
    which are official, free and keyless. Raises RequestException only if all of them are unreachable."""
    results, errors = [], 0
    try:
        results = ddg_results(net.get_text("https://html.duckduckgo.com/html/", {"q": q}, browser=True))
    except requests.RequestException:
        errors += 1
    if results:
        return results
    try:
        ia = net.get_json("https://api.duckduckgo.com/", {"q": q, "format": "json", "no_html": 1, "skip_disambig": 1})
        if ia.get("AbstractText"):
            results.append({"title": ia.get("Heading") or q, "url": ia.get("AbstractURL", ""),
                            "snippet": ia["AbstractText"]})
        if ia.get("Answer"):
            results.insert(0, {"title": q, "url": "", "snippet": str(ia["Answer"])})
    except (requests.RequestException, ValueError):
        errors += 1
    try:
        wiki = net.get_json("https://en.wikipedia.org/w/api.php", {
            "action": "query", "list": "search", "srsearch": q, "srlimit": 3, "format": "json"})
        for hit in wiki.get("query", {}).get("search", []):
            results.append({"title": hit["title"], "snippet": _strip_html(hit.get("snippet", "")),
                            "url": "https://en.wikipedia.org/wiki/" + urllib.parse.quote(hit["title"].replace(" ", "_"))})
    except (requests.RequestException, ValueError):
        errors += 1
    if not results and errors == 3:
        raise requests.ConnectionError("no search source reachable")
    return results


@skill("search.web")
def web_search(s, intent):
    q = intent.slots.get("query")
    if not q:
        return Reply("What should I search for?")
    try:
        results = search(s.net, q)
    except requests.RequestException as exc:
        return _offline(exc)
    if not results:
        s.pc.open_url("https://duckduckgo.com/?q=" + urllib.parse.quote(q))
        return Reply("I couldn't read the results, so I've opened them in your browser.")
    top = results[0]
    site = urllib.parse.urlparse(top["url"]).netloc.removeprefix("www.")
    answer = _first_sentences(top["snippet"]) or top["title"]

    def open_it():
        s.pc.open_url(top["url"])
        return Reply("Opening it.")
    return confirm(f"From {site}: {answer} Want me to open it?", open_it, on_no="Okay.")


@skill("search.youtube")
def youtube(s, intent):
    q = intent.slots.get("query", "")
    s.pc.open_url("https://www.youtube.com/results?search_query=" + urllib.parse.quote(q))
    return Reply(f"Here's YouTube for {q}.")


@skill("search.google")
def google(s, intent):
    q = intent.slots.get("query", "")
    s.pc.open_url("https://www.google.com/search?q=" + urllib.parse.quote(q))
    return Reply(f"Searching Google for {q}.")


@skill("web.open")
def open_site(s, intent):
    site = intent.slots.get("site", "")
    if s.pc.open_app(site):            # a known site (youtube, gmail...) or something.com
        return Reply(f"Opening {site}.")
    s.pc.open_url("https://duckduckgo.com/?q=" + urllib.parse.quote("! " + site))   # "!" = go to the top result
    return Reply(f"Opening the {site} website.")


@skill("news.get")
def news(s, intent):
    import xml.etree.ElementTree as ET
    topic = (intent.slots.get("topic") or "").strip()
    base = "https://news.google.com/rss"
    url = f"{base}/search?q={urllib.parse.quote(topic)}&hl=en-IN&gl=IN&ceid=IN:en" if topic else f"{base}?hl=en-IN&gl=IN&ceid=IN:en"
    try:
        items = ET.fromstring(s.net.get_text(url)).findall("./channel/item")
    except (requests.RequestException, ET.ParseError) as exc:
        return _offline(exc)
    titles = [re.sub(r"\s+-\s+[^-]+$", "", (i.findtext("title") or "")).strip() for i in items[:3]]
    titles = [t for t in titles if t]
    if not titles:
        return Reply(f"I couldn't find any news{' about ' + topic if topic else ''}.")
    lead = f"The top headlines{' about ' + topic if topic else ''}: "
    return Reply(lead + " ... ".join(t.rstrip(".") + "." for t in titles))


FEEDS = {
    "world": {"BBC": "https://feeds.bbci.co.uk/news/world/rss.xml", "Al Jazeera": "https://www.aljazeera.com/xml/rss/all.xml",
              "New York Times": "https://rss.nytimes.com/services/xml/rss/nyt/World.xml"},
    "finance": {"BBC Business": "https://feeds.bbci.co.uk/news/business/rss.xml",
                "New York Times": "https://rss.nytimes.com/services/xml/rss/nyt/Business.xml",
                "Economic Times": "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms"},
}


@skill("news.briefing")
def news_briefing(s, intent):
    """The top story from each of several outlets, fetched at the same time."""
    import xml.etree.ElementTree as ET
    from concurrent.futures import ThreadPoolExecutor
    kind = intent.slots["kind"]

    def top(feed):
        outlet, url = feed
        try:
            title = ET.fromstring(s.net.get_text(url)).findtext("./channel/item/title")
        except (requests.RequestException, ET.ParseError) as exc:
            log.warning("no news from %s: %s", outlet, exc)
            return None
        return f"{outlet}: {title.strip().rstrip('.')}." if title else None
    with ThreadPoolExecutor(len(FEEDS[kind])) as pool:
        stories = [t for t in pool.map(top, FEEDS[kind].items()) if t]
    if not stories:
        return Reply("I can't reach the news sites right now.")
    return Reply(f"The {kind} headlines. " + " ... ".join(stories))


# ── Music ────────────────────────────────────────────────────────────────────

@skill("music.play")
def play(s, intent):
    q = intent.slots.get("query", "").strip()
    if q in ("music", "some music", "a song", "something"):
        q = "lofi hip hop live"
    try:
        html = s.net.get_text("https://www.youtube.com/results", {"search_query": q}, browser=True)
        vid = re.search(r'"videoId":"([\w-]{11})"', html)
    except requests.RequestException as exc:
        return _offline(exc)
    if vid:
        s.pc.open_url(f"https://www.youtube.com/watch?v={vid.group(1)}")
        return Reply(f"Playing {q} on YouTube.")
    s.pc.open_url("https://www.youtube.com/results?search_query=" + urllib.parse.quote(q))
    return Reply(f"Here are the YouTube results for {q}.")
