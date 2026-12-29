"""Ensure the hosting entry point serves both pages and API."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend import db
from main import app


class DeploymentTests(unittest.TestCase):
    def test_frontend_and_database(self):
        self.enterContext(patch.dict("os.environ", {
            "VERCEL": "0", "FORELI_DATABASE_URL": "", "DATABASE_URL": "", "POSTGRES_URL": "",
        }))
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(db, "DB_PATH", Path(folder) / "test.db"), TestClient(app) as client:
                for path in ("/", "/login", "/register", "/assets/js/auth.js", "/dashboard"):
                    self.assertEqual(client.get(path).status_code, 200, path)
                self.assertEqual(client.get("/api/health").json()["database"], "connected")
