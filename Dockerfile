FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
WORKDIR /srv
COPY pyproject.toml uv.lock* ./
RUN uv sync --no-dev --no-install-project
COPY . .
ENV PATH="/srv/.venv/bin:$PATH"
EXPOSE 8000
# --no-access-log: access lines would carry /api/invites/<token> (the secret); main.py logs refusals by route template.
# --no-proxy-headers: the app reads X-Forwarded-For itself (TRUSTED_PROXY_HOPS). uvicorn would otherwise replace the
# socket address with the caller's header whenever the peer is 127.0.0.1, which makes the per-address limits dodgeable.
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers", "--no-access-log"]
