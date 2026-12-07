# Investor-facts MCP server for one listed company. Read-only, public facts only.
# Build:  docker build -t ticker-visibility .
# Run:    docker run -p 8000:8000 -e TV_BASE_URL=https://agent.example.com -e SEC_USER_AGENT="Company IR investors@example.com" ticker-visibility
# ANTHROPIC_API_KEY is optional; without it the ask tool answers with a disabled message.
FROM python:3.14-slim

COPY --from=ghcr.io/astral-sh/uv:0.10.3 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Dependencies first so the layer is cached across code changes.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY ticker_visibility ./ticker_visibility
COPY company ./company
RUN uv sync --frozen --no-dev --no-editable

COPY entrypoint.sh ./entrypoint.sh
RUN useradd --create-home --uid 10001 app && chown -R app:app /app && chmod 755 /app/entrypoint.sh

# Starts as root only to hand the mounted cache volume to the app user; the server itself runs as app (entrypoint.sh).
ENV PATH="/app/.venv/bin:$PATH"     TV_HOST=0.0.0.0     PORT=8000     TV_PROFILE=company/hyft.yaml     TV_BASE_URL=http://127.0.0.1:8000

EXPOSE 8000
ENTRYPOINT ["/app/entrypoint.sh"]
CMD ["tv", "serve"]
