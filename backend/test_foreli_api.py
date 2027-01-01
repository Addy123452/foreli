"""Test production routes with a temporary database and offline weather data."""
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend import db
from backend.accident_risk import compute_accident_risk
from backend.main import app
from backend.weather import WeatherError, summarize_forecast


def interval(utc, weather_id, description, pop, temp):
    return {"dt_txt": utc, "main": {"temp": temp}, "pop": pop,
            "weather": [{"id": weather_id, "description": description, "icon": "10d"}]}


class WeatherTests(unittest.TestCase):
    def test_city_day_and_storm(self):
        data = {"cod": "200", "city": {"name": "Noida", "timezone": 19800, "country": "IN"},
                "list": [
                    interval("2026-10-16 21:00:00", 800, "clear sky", 0, 30),
                    interval("2026-10-17 21:00:00", 200, "thunderstorm", 0.9, 19),
                    interval("2026-10-18 06:00:00", 800, "clear sky", 0, 26),
                    interval("2026-10-18 21:00:00", 600, "snow", 1, -3),
                ]}
        forecast = summarize_forecast(data, "Noida", now=datetime(2026, 10, 16, 20, tzinfo=timezone.utc))
        tom = forecast["tomorrow"]
        self.assertEqual(tom["date"], "2026-10-18")
        self.assertEqual((tom["temp_min"], tom["temp_max"], tom["pop"]), (19, 26, 90))
        self.assertEqual(tom["conditions"], ["thunderstorm"])
        with patch("backend.accident_risk.fetch_forecast", return_value=forecast):
            risk = compute_accident_risk({"commute_mode": "drive", "commute_minutes": 45}, "Noida")
        self.assertEqual(risk["weather"]["city"], "Noida")
        self.assertEqual(risk["score"], 45)

    def test_negative_offset(self):
        data = {"cod": 200, "city": {"timezone": -18000},
                "list": [interval("2026-10-18 03:00:00", 500, "light rain", 0.7, 10)]}
        tom = summarize_forecast(data, "Example", now=datetime(2026, 10, 17, 2, tzinfo=timezone.utc))["tomorrow"]
        self.assertEqual((tom["date"], tom["conditions"]), ("2026-10-17", ["rain"]))

    def test_missing_commute_and_unavailable_weather(self):
        self.assertIsNone(compute_accident_risk({})["score"])
        self.assertIsNone(compute_accident_risk({"commute_mode": "none", "commute_minutes": 80})["score"])
        with patch("backend.accident_risk.fetch_forecast", side_effect=WeatherError()):
            risk = compute_accident_risk({"commute_mode": "drive", "commute_minutes": 45}, "Noida")
        self.assertEqual(risk["score"], 25)
        self.assertIsNone(risk["weather"])
        self.assertIn("Profile only", " ".join(risk["factors"]))


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", {
            "VERCEL": "0", "FORELI_DATABASE_URL": "", "DATABASE_URL": "", "POSTGRES_URL": "",
        }))
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(db, "DB_PATH", Path(directory) / "test.db"))
        self.enterContext(patch.dict(os.environ, {"FORELI_WEATHER_ENABLED": "0", "FORELI_WEATHER_API_KEY": "", "FORELI_COOKIE_SECURE": "0"}))
        self.client = self.enterContext(TestClient(app))
        self.register("first")

    def register(self, name):
        result = self.client.post("/api/auth/register", json={
            "email": f"{name}@example.test", "password": "temporary-fixture",
        })
        self.assertEqual(result.status_code, 200, result.text)

    def test_session_committed_before_response(self):
        visible = []

        async def observe(scope, receive, send):
            async def outgoing(message):
                if message["type"] == "http.response.start":
                    conn = db.connect()
                    try:
                        visible.append(conn.execute(
                            """SELECT count(*) FROM sessions JOIN users ON users.id=sessions.user_id
                               WHERE users.email='observed@example.test'"""
                        ).fetchone()[0])
                    finally:
                        conn.close()
                await send(message)

            await app(scope, receive, outgoing)

        response = TestClient(observe).post("/api/auth/register", json={
            "email": "observed@example.test", "password": "temporary-fixture"
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(visible, [1])

    def test_quiz_and_travel(self):
        self.assertEqual(self.client.get("/quiz.html").status_code, 200)
        self.assertIsNone(self.client.get("/api/accident-risk/").json()["score"])
        profile = {"city": "Noida", "commute_mode": "drive", "commute_minutes": 50,
                   "sleep_hours": 7.5, "stress_level": 3, "work_type": "office"}
        self.assertEqual(self.client.post("/api/auth/profile", json=profile).status_code, 200)
        update = self.client.post("/api/auth/profile", json={"stress_level": 2}).json()
        self.assertEqual((update["sleep_hours"], update["commute_minutes"]), (7.5, 50))
        self.assertEqual(self.client.get("/api/accident-risk/").json()["score"], 25)

    def test_completed_timestamp(self):
        with patch("backend.routers.tasks.now_iso", return_value="2025-01-01T10:00:00"):
            task = self.client.post("/api/tasks", json={"title": "done", "status": "done"}).json()
        self.assertEqual(task["completed_at"], "2025-01-01T10:00:00")
        url = f"/api/tasks/{task['id']}"
        modified = self.client.patch(url, json={"status": "done", "title": "updated"}).json()
        self.assertEqual(task["completed_at"], modified["completed_at"])
        self.assertIsNone(self.client.patch(url, json={"status": "todo"}).json()["completed_at"])

    def test_refresh_feedback_and_accounts(self):
        due = (datetime.now() - timedelta(days=1)).isoformat()
        created = self.client.post("/api/tasks", json={"title": "overdue", "due_at": due}).json()
        alerts = self.client.get("/api/predictions").json()
        self.assertEqual(len(alerts), 1)
        alert = alerts[0]
        feedback = f"/api/predictions/{alert['id']}/feedback"
        self.assertEqual(self.client.post(feedback, json={"feedback": "accurate"}).status_code, 200)
        self.client.patch(f"/api/tasks/{created['id']}", json={"priority": "high"})
        current = self.client.post("/api/predictions/refresh").json()[0]
        self.assertEqual((current["id"], current["feedback"], current["risk_level"]),
                         (alert["id"], "accurate", "high"))
        report = self.client.get("/api/predictions/analytics").json()
        self.assertEqual(report["by_type"]["delay"]["feedback_accuracy"], 1)
        self.assertIsNone(report["by_type"]["overload"]["feedback_accuracy"])
        self.assertIsNone(report["deadline_replay"]["accuracy"])
        self.register("second")
        self.assertEqual(self.client.get("/api/predictions").json(), [])
        self.assertEqual(self.client.get("/api/predictions/analytics").json()["total"], 0)
        self.assertEqual(self.client.post(feedback, json={"feedback": "inaccurate"}).status_code, 404)

    def test_recovery_rotation_and_session_revocation(self):
        path = "/api/auth/recovery-code"
        original = {"password": "temporary-fixture"}
        self.assertEqual(self.client.post(path, json={"password": "incorrect"}).status_code, 403)
        old = self.client.post(path, json=original).json()["code"]
        issued = self.client.post(path, json=original)
        self.assertEqual(issued.headers["cache-control"], "no-store")
        code = issued.json()["code"]
        self.assertNotIn("recovery_hash", self.client.get("/api/auth/me").json())
        self.client.post("/api/auth/logout")
        self.assertEqual(self.client.post(path, json=original).status_code, 401)
        credentials = {"email": "first@example.test", **original}
        self.client.post("/api/auth/login", json=credentials)
        old_session = self.client.cookies.get("foreli_session")

        def reset(token):
            return self.client.post("/api/auth/reset", json={"token": token, "password": "updated-test"}).status_code

        self.assertEqual(reset(old), 400)
        self.assertEqual(reset(code), 200)
        self.assertEqual(reset(code), 400)
        self.client.cookies.set("foreli_session", old_session)
        self.assertEqual(self.client.get("/api/auth/me").status_code, 401)
        self.assertEqual(self.client.post("/api/auth/login", json=credentials).status_code, 401)
        credentials["password"] = "updated-test"
        self.assertEqual(self.client.post("/api/auth/login", json=credentials).status_code, 200)

    def test_optional_mail_no_token_in_response_or_host_override(self):
        body = {"email": "first@example.test"}
        with patch.dict(os.environ, {"FORELI_SMTP_HOST": ""}):
            self.assertFalse(self.client.get("/api/auth/recovery-options").json()["email"])
            self.assertEqual(self.client.post("/api/auth/forgot", json=body).status_code, 503)
        mail = {"FORELI_SMTP_HOST": "example.test", "FORELI_SMTP_FROM": "app@example.test",
                "FORELI_PUBLIC_ORIGIN": "https://foreli.example.test"}
        with patch.dict(os.environ, mail), patch("backend.routers.auth.send_email") as send:
            self.assertTrue(self.client.get("/api/auth/recovery-options").json()["email"])
            for payload in (body, body, {"email": "missing@example.test"}):
                response = self.client.post("/api/auth/forgot", json=payload, headers={"Host": "other.example.test"})
                self.assertEqual(response.json(), {"ok": True})
            send.assert_called_once()
            message = send.call_args.args[-1]
            self.assertIn("https://foreli.example.test/reset.html#token=", message)
            token = message.split("#token=")[1].split()[0]
            data = {"token": token, "password": "renewed-password"}
            self.assertEqual(self.client.post("/api/auth/reset", json=data).status_code, 200)
            self.assertEqual(self.client.post("/api/auth/reset", json=data).status_code, 400)

    def test_meteo_local_days_and_unavailable_forecast(self):
        from backend.weather import _cached
        _cached.cache_clear()
        self.addCleanup(_cached.cache_clear)
        geo = {"results": [{"name": "Noida", "country_code": "IN", "latitude": 28.5, "longitude": 77.4}]}
        data = {"daily": {"time": ["2027-01-0" + str(i) for i in range(1, 7)],
                          "temperature_2m_max": [20] * 6, "temperature_2m_min": [10] * 6,
                          "weather_code": [0, 95, 1, 63, 71, 3],
                          "precipitation_probability_max": [5, 80, None, 70, 90, 10]}}
        self.client.post("/api/auth/profile", json={"city": "Noida, IN", "commute_mode": "drive",
                                                     "commute_minutes": 50})
        with patch.dict(os.environ, {"FORELI_WEATHER_ENABLED": "1"}), patch(
                "backend.weather._read_json", side_effect=[geo, data, {}, OSError()]) as read:
            forecast = self.client.get("/api/weather/forecast", params={"city": "Noida, IN"}).json()
            self.assertEqual(read.call_args_list[0].args[1]["countryCode"], "IN")
            self.assertEqual(read.call_args_list[1].args[1]["timezone"], "auto")
            self.assertEqual(forecast["tomorrow"]["date"], "2027-01-02")
            result = self.client.get("/api/accident-risk/").json()
            self.assertEqual(result["score"], 45)
            self.assertEqual(len(result["weather"]["outlook"]), 5)
            self.assertIsNone(result["weather"]["outlook"][1]["pop"])
            self.assertEqual(read.call_count, 2)
            self.assertIsNone(self.client.get("/api/weather/forecast?city=Unknown").json()["tomorrow"])
            self.client.post("/api/auth/profile", json={"city": "Elsewhere"})
            unavailable = self.client.get("/api/accident-risk/").json()
            self.assertEqual(unavailable["score"], 25)
            self.assertIn("unavailable", unavailable["weather_note"])

    def test_prospective_results_use_saved_cutoff(self):
        def report():
            return self.client.get("/api/predictions/analytics").json()["live_deadlines"]

        def task(status, due):
            return self.client.post("/api/tasks", json={"title": "Sample", "status": status,
                                                        "due_at": due}).json()["id"]

        later = (datetime.now() + timedelta(days=1)).isoformat()
        past = (datetime.now() - timedelta(days=1)).isoformat()
        for _ in range(3):
            task("done", past)
        self.assertEqual(report()["evaluated"], 0)
        task_id = task("todo", later)
        self.assertEqual(report()["pending"], 1)
        url = f"/api/tasks/{task_id}"
        self.client.post(url + "/toggle")
        self.assertEqual(report()["evaluated"], 1)
        self.assertIsNone(report()["accuracy"])
        self.client.patch(url, json={"due_at": past})
        self.client.post(url + "/toggle")
        self.client.post(url + "/toggle")
        with db.connect() as conn:
            scores = conn.execute("SELECT * FROM deadline_forecasts").fetchall()
            self.assertEqual(len(scores), 1)
            self.assertEqual(scores[0]["probability"], .8)
            self.assertEqual(scores[0]["outcome"], 0)
        conn.close()
        for _ in range(19):
            ident = task("todo", later)
            self.client.patch(f"/api/tasks/{ident}", json={"status": "done"})
        self.assertEqual(report()["evaluated"], 20)
        self.assertIsNotNone(report()["brier"])
        ident = task("todo", later)
        self.client.patch(f"/api/tasks/{ident}", json={"status": "cancelled"})
        self.assertEqual(report()["pending"], 0)
        self.register("unrelated")
        self.assertEqual(report()["evaluated"], 0)

    def test_city_clock_and_deadline_cutoff(self):
        from zoneinfo import ZoneInfo
        from backend.clocks import local_time, resolve_zone
        zone = ZoneInfo("Asia/Kolkata")
        instant = datetime(2027, 1, 1, 20, tzinfo=timezone.utc)
        self.assertEqual(local_time(instant, zone), datetime(2027, 1, 2, 1, 30))
        self.assertIsNone(resolve_zone("Invalid/Timezone"))
        due = (datetime.now(zone) - timedelta(minutes=10)).replace(tzinfo=None).isoformat()
        self.client.headers.update({"X-Foreli-Timezone": "Asia/Kolkata"})
        self.client.post("/api/tasks", json={"title": "Due locally", "due_at": due})
        self.assertEqual(self.client.get("/api/stats").json()["overdue"], 1)
        self.assertEqual(self.client.get("/api/predictions").json()[0]["type"], "delay")
