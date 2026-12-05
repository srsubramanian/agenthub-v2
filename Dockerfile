# One image, two processes. ECS task definitions pick the command:
#   API:    uvicorn teamhub_api.main:app --host 0.0.0.0 --port 8000
#   Worker: python -m teamhub_agents.worker
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY packages ./packages
COPY services ./services
COPY migrations ./migrations
RUN uv sync --frozen --no-dev --all-packages
ENV PATH="/app/.venv/bin:$PATH"
CMD ["uvicorn", "teamhub_api.main:app", "--host", "0.0.0.0", "--port", "8000"]
