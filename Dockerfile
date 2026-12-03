# syntax=docker/dockerfile:1
# ---- build: install the package into an isolated prefix ----
FROM python:3.12-slim AS build
WORKDIR /src
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install --prefix=/install .

# ---- runtime: small, non-root ----
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    # Safe defaults: the image refuses to start unless it is fully configured for production.
    MCPSP_ENVIRONMENT=production \
    MCPSP_BACKEND=graph \
    MCPSP_AUTH_MODE=entra \
    MCPSP_HOST=0.0.0.0 \
    MCPSP_PORT=8080
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app
COPY --from=build /install /usr/local
USER 10001
EXPOSE 8080
# Cloud Run injects $PORT; the CLI honours it.
CMD ["mcp-sharepoint", "serve"]
