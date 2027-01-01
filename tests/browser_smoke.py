"""Exercise signup, profile, alerts and updates against a disposable local app."""
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from time import sleep
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
URL = "http://127.0.0.1:8189"


def run(page, attempt):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(URL + "/register.html")
    page.fill("#register-email", f"browser{attempt}@example.test")
    for key in ("password", "confirm"):
        page.fill("#register-" + key, "test-password-only")
    page.click("form button[type=submit]")
    page.wait_for_url("**/quiz.html")
    page.fill("#q-city", "Noida")
    page.click("#quizNext")
    page.click('[data-val="drive"]')
    page.click("#quizNext")
    page.fill("#q-commute-minutes", "50")
    page.click("#quizNext")
    page.click('[data-val="office"]')
    page.click("#quizNext")
    page.fill("#q-sleep-hours", "7.5")
    page.click("#quizNext")
    page.click('[data-val="3"]')
    page.click("#quizNext")
    page.wait_for_url("**/dashboard.html")
    expect(page.locator("#accidentScore")).to_have_text("25")
    expect(page.locator("#weatherNote")).to_be_visible()
    assert page.locator("#weatherSource").inner_text() == ""
    profile = page.request.get(URL + "/api/auth/profile").json()
    assert profile["sleep_hours"] == 7.5 and profile["commute_minutes"] == 50

    if attempt == 0:
        # Verify rendering without depending on weather service uptime.
        days = [{"date": f"2027-01-0{i}", "description": "Thunderstorms", "icon": "11d",
                 "temp_min": 12, "temp_max": 22, "pop": 80} for i in range(2, 7)]
        weather = {**days[0], "city": "Noida", "country": "IN", "source": "Open-Meteo",
                   "outlook": days, "units": "metric"}
        endpoint = "**/api/accident-risk/"
        page.route(endpoint, lambda route: route.fulfill(json={"weather": weather,
                   "score": 45, "level": "medium", "factors": ["Thunderstorms"]}))
        page.click("#retryWeather")
        expect(page.locator(".outlook-day")).to_have_count(5)
        expect(page.locator("#weatherCity")).to_contain_text("Noida")
        expect(page.locator("#weatherTemp")).to_have_text("22°C")
        expect(page.locator("#accidentScore")).to_have_text("45")
        page.set_viewport_size({"width": 375, "height": 810})
        assert page.locator("#weatherCard").evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        page.set_viewport_size({"width": 1280, "height": 720})
        page.unroute(endpoint)
        page.click("#retryWeather")
        expect(page.locator(".outlook-day")).to_have_count(0)
        expect(page.locator("#accidentScore")).to_have_text("25")

    start = (datetime.now() + timedelta(days=1)).replace(hour=9, minute=0)
    for name in ("Review", "Practice"):
        page.click("#newTaskBtn")
        page.fill("#taskTitle", name)
        page.fill("#taskStart", start.strftime("%Y-%m-%dT%H:%M"))
        page.fill("#taskEstimate", "60")
        page.click("#saveTaskBtn")
        expect(page.locator("#taskModal")).to_be_hidden()
    expect(page.locator("#riskList")).to_contain_text("Schedule conflict")
    assert len(page.request.get(URL + "/api/tasks").json()) == 2
    page.click(".nav-item[data-view=predictions]")
    expect(page.locator("#predictionAnalytics")).to_contain_text("Deadline replay")
    page.click('[data-feedback="accurate"]')
    expect(page.locator("#predictionAnalytics")).to_contain_text("1/1 rated accurate")
    expect(page.locator("#liveDeadlines")).to_contain_text("20 scored tasks")
    page.click(".slot-action")
    assert page.input_value("#taskStart") == start.replace(hour=10).strftime("%Y-%m-%dT%H:%M")
    before = page.request.get(URL + "/api/tasks").json()
    assert len({task["scheduled_at"] for task in before}) == 1
    page.click("#saveTaskBtn")
    expect(page.locator("#taskModal")).to_be_hidden()
    expect(page.locator("#predictionsList")).not_to_contain_text("Schedule conflict")
    assert len({t["scheduled_at"] for t in page.request.get(URL + "/api/tasks").json()}) == 2

    page.click("#recoveryBtn")
    page.fill("#recoveryPassword", "test-password-only")
    page.click("#recoveryForm button")
    expect(page.locator("#recoveryCode")).to_be_visible()
    code = page.locator("#recoveryCode").inner_text()
    assert code.startswith("FL-")
    page.click("#savedCode")
    expect(page.locator("#recoveryCode")).to_have_text("")
    page.click("#logoutBtn")
    page.wait_for_url("**/index.html")
    page.goto(URL + "/forgot.html")
    page.click(".recovery-start")
    page.fill("#reset-token", code)
    page.fill("#reset-password", "new-fixture-password")
    page.fill("#reset-confirm", "new-fixture-password")
    page.click("form button[type=submit]")
    page.wait_for_url("**/login.html")
    page.fill("#login-email", f"browser{attempt}@example.test")
    page.fill("#login-password", "new-fixture-password")
    page.click("form button[type=submit]")
    page.wait_for_url("**/dashboard.html")
    expect(page.locator("#userEmail")).to_contain_text(f"browser{attempt}@example.test")
    assert len(page.request.get(URL + "/api/tasks").json()) == 2
    assert not errors, errors
    print("Browser check passed: signup, saved inputs, two tasks, conflict, feedback, rescheduling, recovery and login.")


if __name__ == "__main__":
    url = os.getenv("FORELI_DATABASE_URL")
    if url and not url.endswith("@localhost:5432/foreli_test"):
        raise RuntimeError("Use only a disposable local PostgreSQL test database")
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, DATABASE_URL="", POSTGRES_URL="", VERCEL="0", FORELI_DB_PATH=str(Path(tmp) / "browser.db"),
                   FORELI_WEATHER_ENABLED="0", FORELI_SMTP_HOST="", FORELI_WEATHER_API_KEY="", FORELI_COOKIE_SECURE="0")
        server = subprocess.Popen([sys.executable, "-m", "uvicorn", "backend.main:app",
                                   "--host", "127.0.0.1", "--port", "8189"], cwd=ROOT, env=env)
        try:
            for attempt in range(60):
                if server.poll() is not None:
                    raise RuntimeError("Test server stopped")
                try:
                    with urlopen(URL + "/api/health", timeout=1):
                        break
                except OSError:
                    sleep(0.2)
            else:
                raise RuntimeError("Test server did not start")
            with sync_playwright() as driver:
                binary = os.getenv("FORELI_TEST_CHROMIUM")
                browser = driver.chromium.launch(channel=None if binary else "chrome",
                                                 executable_path=binary, headless=True)
                for attempt in range(3):
                    page = browser.new_page()
                    run(page, attempt)
                    page.close()
                browser.close()
        finally:
            server.terminate()
            server.wait(timeout=10)
