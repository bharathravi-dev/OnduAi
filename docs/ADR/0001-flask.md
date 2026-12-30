# 1. Flask instead of FastAPI

2026-12-29. Accepted by Bharath. Agreement of the other team members is not yet confirmed.

The specification names FastAPI. Bharath asked for Flask. Agents will run in a separate worker, so the API only does
short requests and progress streams, which Flask handles with Gunicorn threads. `flask-openapi3` keeps the Pydantic
models and the OpenAPI document the specification requires. The API contract is unchanged, so a later move to FastAPI
would mainly replace `app/api`, `app/auth/access.py` and `app/main.py`.
