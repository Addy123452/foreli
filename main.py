"""Vercel entry point for the frontend and backend package."""
import os

if os.getenv("VERCEL") == "1":
    os.environ["FORELI_COOKIE_SECURE"] = "1"

from backend.main import app

__all__ = ["app"]
