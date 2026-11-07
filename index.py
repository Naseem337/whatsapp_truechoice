"""Vercel entry point for the dashboard showcase (Vercel looks for index.py at the top level first).
It only re-exports the demo app from api/index.py; the real bot runs on Render, never here."""

from api.index import app  # noqa: F401
