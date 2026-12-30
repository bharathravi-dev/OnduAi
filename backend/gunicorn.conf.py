"""Threads, because each live progress stream will hold one connection open."""

import os

bind = "0.0.0.0:8000"
worker_class = "gthread"
workers = int(os.environ.get("WEB_WORKERS", "2"))
threads = int(os.environ.get("WEB_THREADS", "16"))
timeout = 60
accesslog = "-"
access_log_format = '%(h)s "%(m)s %(U)s" %(s)s %(L)ss'  # no query strings or tokens
control_socket_disable = True  # the container is managed by Docker
