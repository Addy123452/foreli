"""Vercel entry point for the frontend and backend package."""
import os

if os.getenv("VERCEL") == "1":
    # A serverless instance only has temporary storage.
    os.environ["FORELI_DB_PATH"] = "/tmp/foreli-demo.db"
    os.environ["FORELI_COOKIE_SECURE"] = "1"

from backend.main import app

__all__ = ["app"]
