FROM python:3.13-slim
RUN pip install --no-cache-dir uv==0.11.32
WORKDIR /srv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1 PATH="/srv/.venv/bin:$PATH"
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev
COPY alembic.ini gunicorn.conf.py ./
COPY migrations ./migrations
COPY app ./app
RUN useradd --system --uid 10001 onduai && mkdir /models /files && chown onduai /models /files
# The user has no home folder, so the search models are downloaded, and cached, in /models only.
ENV HF_HOME=/models/huggingface HF_HUB_DISABLE_XET=1
USER onduai
EXPOSE 8000
CMD ["gunicorn", "app.main:create_app()"]
