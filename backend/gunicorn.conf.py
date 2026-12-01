"""Gunicorn settings for the Render deploy (SEC-20, I-7).

Run with:  gunicorn backend.wsgi -c gunicorn.conf.py

Libby streams for up to LIBBY_TIMEOUT_SECONDS (max 60), so workers must be threaded and the worker
timeout must stay well above that. Each streaming request holds a database session, so keep
WEB_CONCURRENCY x GUNICORN_THREADS below the database pool size.
"""
import os

wsgi_app = "backend.wsgi"
worker_class = "gthread"
threads = int(os.environ.get("GUNICORN_THREADS", "4"))
workers = int(os.environ.get("WEB_CONCURRENCY", "2"))
timeout = 90
graceful_timeout = 30
bind = "0.0.0.0:" + os.environ.get("PORT", "8000")
