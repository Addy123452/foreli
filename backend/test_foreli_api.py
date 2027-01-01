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
