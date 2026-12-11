"""Vercel Python serverless entrypoint for Poopal.

Vercel imports this module and serves the `handler` class (a BaseHTTPRequestHandler subclass).
Locally you keep using:  .venv/bin/python web_app.py
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
os.chdir(ROOT)  # relative paths like data/germany_toilets.csv resolve against the repo root

from web_app import LooHandler  # noqa: E402


class handler(LooHandler):  # noqa: N801 (Vercel looks for the name `handler`)
    pass
