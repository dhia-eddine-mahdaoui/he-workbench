FROM node:22-bookworm-slim AS assets
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY assets ./assets
COPY reports ./reports
RUN npm run build && npm prune --omit=dev

FROM python:3.13-slim-bookworm
WORKDIR /app
ENV PYTHONUNBUFFERED=1 UV_PYTHON_DOWNLOADS=never UV_HTTP_TIMEOUT=90 PATH="/app/.venv/bin:$PATH"
COPY --from=ghcr.io/astral-sh/uv:0.10.0 /uv /usr/local/bin/uv
COPY --from=assets /usr/local/bin/node /usr/local/bin/node
COPY --from=assets /app/node_modules ./node_modules
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY manage.py ./
COPY reports ./reports
COPY workbench ./workbench
COPY scripts ./scripts
COPY --from=assets /app/reports/static/reports/report.css ./reports/static/reports/report.css
RUN python manage.py collectstatic --noinput \
    && groupadd --system workbench \
    && useradd --system --gid workbench workbench \
    && mkdir /app/private-media \
    && chown workbench:workbench /app/private-media
USER workbench
EXPOSE 8000
CMD ["gunicorn", "workbench.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "2", "--access-logfile", "-"]
