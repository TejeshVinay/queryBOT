ARG NODE_IMAGE
ARG PYTHON_IMAGE
ARG UV_IMAGE
FROM ${NODE_IMAGE} AS frontend
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM ${UV_IMAGE} AS uv

FROM ${PYTHON_IMAGE}
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
ENV QB_FRONTEND_DIST=/opt/querybot/frontend
WORKDIR /opt/querybot/backend
COPY --from=uv /uv /usr/local/bin/uv
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY backend/alembic.ini ./
COPY backend/alembic/ ./alembic/
COPY backend/app/ ./app/
COPY backend/scripts/ ./scripts/
COPY skills/ /opt/querybot/skills/
COPY THIRD_PARTY_NOTICES.md /opt/querybot/
COPY --from=frontend /frontend/dist /opt/querybot/frontend
RUN mkdir -p /opt/querybot/backend/data && chown 65532:65532 /opt/querybot/backend/data
USER 65532:65532
EXPOSE 8000
CMD [".venv/bin/uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
