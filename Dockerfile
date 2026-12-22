ARG PYTHON_IMAGE
ARG UV_IMAGE
FROM ${UV_IMAGE} AS uv
FROM ${PYTHON_IMAGE}
COPY --from=uv /uv /uvx /usr/local/bin/
WORKDIR /service
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-cache
COPY app ./app
CMD ["uv", "run", "--locked", "--no-sync", "python", "-m", "app.main"]
