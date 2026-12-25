# The API and the web interface in one image. The models stay in Ollama, outside of the container: on a Mac a container
# cannot use the GPU, which would make every answer many times slower.

FROM node:24-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web ./
RUN npm run build

FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PATH=/app/.venv/bin:$PATH
# Dependencies first: they change rarely, so this layer is reused when only the code changes.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project
COPY src src
COPY config config
COPY datasets datasets
COPY --from=web /web/dist web/dist
# The program writes to these folders: measurements, edited test questions and baselines.
RUN uv sync --locked --no-dev && useradd --create-home app && install -d -o app data evaluation && chown -R app datasets
USER app
VOLUME /app/data
EXPOSE 8000
CMD ["uvicorn", "lab.api.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
