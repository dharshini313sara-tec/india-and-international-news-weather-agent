"""Daily Weather + News Agent.

Algorithm:
1. Get the city's latitude/longitude (Open-Meteo geocoding).
2. Get today's weather and convert the weather code to a condition.
3. Get the top 2 international and top 2 Indian news (free RSS).
4. Print the report in the console.
5. Email the report, if Gmail details are set.
"""

import html
import os
import smtplib
import ssl
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
import requests

load_dotenv(Path(__file__).resolve().with_name(".env"))

CITY = os.getenv("CITY") or "Coimbatore"
TIMEZONE = "Asia/Kolkata"
HEADERS = {"User-Agent": "Mozilla/5.0 (weather-news-agent)"}

# Each list has a main feed and a backup feed
WORLD_FEEDS = [
    "https://feeds.bbci.co.uk/news/world/rss.xml",
    "https://news.google.com/rss/headlines/section/topic/WORLD?hl=en-IN&gl=IN&ceid=IN:en",
]
INDIA_FEEDS = [
    "https://news.google.com/rss/headlines/section/topic/NATION?hl=en-IN&gl=IN&ceid=IN:en",
    "https://www.thehindu.com/news/national/feeder/default.rss",
]

# WMO weather codes used by Open-Meteo
CONDITIONS = {
    0: "Clear sky ☀️",
    1: "Mainly clear 🌤️",
    2: "Partly cloudy ⛅",
    3: "Overcast ☁️",
    45: "Fog 🌫️",
    48: "Rime fog 🌫️",
    51: "Light drizzle 🌦️",
    53: "Moderate drizzle 🌦️",
    55: "Dense drizzle 🌧️",
    56: "Light freezing drizzle 🌧️",
    57: "Dense freezing drizzle 🌧️",
    61: "Slight rain 🌦️",
    63: "Moderate rain 🌧️",
    65: "Heavy rain 🌧️",
    66: "Light freezing rain 🌧️",
    67: "Heavy freezing rain 🌧️",
    71: "Slight snowfall 🌨️",
    73: "Moderate snowfall 🌨️",
    75: "Heavy snowfall ❄️",
    77: "Snow grains ❄️",
    80: "Slight rain showers 🌦️",
    81: "Moderate rain showers 🌧️",
    82: "Violent rain showers ⛈️",
    85: "Slight snow showers 🌨️",
    86: "Heavy snow showers ❄️",
    95: "Thunderstorm ⛈️",
    96: "Thunderstorm with slight hail ⛈️",
    99: "Thunderstorm with heavy hail ⛈️",
}


def fetch(url, params=None, retries=3):
    """GET a URL, retrying on temporary failures."""
    for attempt in range(1, retries + 1):
        try:
            response = requests.get(url, params=params, headers=HEADERS, timeout=20)
            response.raise_for_status()
            return response
        except requests.RequestException:
            if attempt == retries:
                raise
            time.sleep(attempt * 3)


def get_weather(city):
    places = fetch(
        "https://geocoding-api.open-meteo.com/v1/search",
        {"name": city, "count": 1},
    ).json().get("results")
    if not places:
        raise ValueError(f"City not found: {city}")
    place = places[0]

    data = fetch(
        "https://api.open-meteo.com/v1/forecast",
        {
            "latitude": place["latitude"],
            "longitude": place["longitude"],
            "current": "temperature_2m,apparent_temperature,relative_humidity_2m,"
                       "weather_code,wind_speed_10m",
            "daily": "temperature_2m_max,temperature_2m_min,"
                     "precipitation_probability_max,weather_code",
            "timezone": TIMEZONE,
            "forecast_days": 1,
        },
    ).json()
    now, day = data["current"], data["daily"]

    return [
        f"City        : {place['name']}, {place.get('country', '')}",
        f"Condition   : {CONDITIONS.get(now['weather_code'], 'Unknown')}",
        f"Temperature : {now['temperature_2m']}°C "
        f"(feels like {now['apparent_temperature']}°C)",
        f"Today       : {CONDITIONS.get(day['weather_code'][0], 'Unknown')}",
        f"Min / Max   : {day['temperature_2m_min'][0]}°C / "
        f"{day['temperature_2m_max'][0]}°C",
        f"Rain chance : {day['precipitation_probability_max'][0]}%",
        f"Humidity    : {now['relative_humidity_2m']}%",
        f"Wind        : {now['wind_speed_10m']} km/h",
    ]


def get_news(feeds, count=2):
    """Return the first `count` (title, link) items from the first working feed."""
    for url in feeds:
        try:
            root = ET.fromstring(fetch(url).content)
            news = [
                (item.findtext("title", "").strip(), item.findtext("link", "").strip())
                for item in root.findall("./channel/item")[:count]
            ]
            if news:
                return news
        except (requests.RequestException, ET.ParseError) as error:
            print(f"Feed failed: {url} -> {error}", file=sys.stderr)
    return []


def format_news(heading, news):
    lines = [heading]
    if not news:
        lines.append("News not available right now.")
    for number, (title, link) in enumerate(news, 1):
        lines.append(f"{number}. {title}\n   {link}")
    return lines


def send_email(subject, body):
    sender = os.getenv("EMAIL_ADDRESS", "").strip()
    password = os.getenv("EMAIL_APP_PASSWORD")
    if password:
        password = "".join(password.split())
    receiver = os.getenv("RECIPIENT_EMAIL", "").strip() or sender

    if not sender or not password:
        missing = []
        if not sender:
            missing.append("EMAIL_ADDRESS")
        if not password:
            missing.append("EMAIL_APP_PASSWORD")
        print(
            "\nEmail skipped. Missing required setting(s): "
            + ", ".join(missing)
            + ". Check the .env file beside main.py.",
            file=sys.stderr,
        )
        return None

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = sender
    message["To"] = receiver
    message.set_content(body)
    message.add_alternative(
        f"<pre style='font-family:Arial;font-size:15px;white-space:pre-wrap'>"
        f"{html.escape(body)}</pre>",
        subtype="html",
    )

    try:
        with smtplib.SMTP("smtp.gmail.com", 587, timeout=30) as server:
            server.ehlo()
            server.starttls(context=ssl.create_default_context())
            server.ehlo()
            auth_methods = server.esmtp_features.get("auth", "").upper().split()
            if "LOGIN" in auth_methods:
                server.user = sender
                server.password = password
                server.auth(
                    "LOGIN",
                    server.auth_login,
                    initial_response_ok=False,
                )
            else:
                server.login(sender, password)
            server.send_message(message)
    except smtplib.SMTPAuthenticationError:
        print(
            "\nEmail failed: Gmail rejected the login. Check EMAIL_ADDRESS and "
            "use a current 16-character Google App Password in .env "
            "(not your regular Gmail password).",
            file=sys.stderr,
        )
        return False
    except smtplib.SMTPServerDisconnected:
        print(
            "\nEmail failed: Gmail closed the SMTP connection during "
            "authentication. Check your network or try again later.",
            file=sys.stderr,
        )
        return False
    except (smtplib.SMTPException, OSError) as error:
        print(f"\nEmail failed: {error}", file=sys.stderr)
        return False

    print("\nEmail sent successfully.")
    return True


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # emoji support on Windows

    today = datetime.now(ZoneInfo(TIMEZONE)).strftime("%d %b %Y, %I:%M %p IST")
    failed = False

    try:
        weather = get_weather(CITY)
    except (requests.RequestException, ValueError, KeyError) as error:
        print(f"Weather failed: {error}", file=sys.stderr)
        weather = ["Weather not available right now."]
        failed = True

    world = get_news(WORLD_FEEDS)
    india = get_news(INDIA_FEEDS)

    report = "\n".join(
        [f"DAILY REPORT - {today}", "", "WEATHER", *weather, ""]
        + format_news("TOP 2 INTERNATIONAL NEWS", world)
        + [""]
        + format_news("TOP 2 INDIAN NEWS", india)
    )
    print(report)
    email_result = send_email(f"Weather & News - {CITY} - {today}", report)

    # A non-zero exit marks the GitHub Actions run as failed
    if failed or not world or not india or email_result is False:
        sys.exit(1)


if __name__ == "__main__":
    main()