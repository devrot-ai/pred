FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY aegis/ aegis/
RUN --mount=type=secret,id=pip_ca \
    if [ -f /run/secrets/pip_ca ]; then export PIP_CERT=/run/secrets/pip_ca; fi; \
    python -m pip install --no-cache-dir ".[postgres]"
USER 10001:10001
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
ENTRYPOINT ["aegis"]
CMD ["serve", "--host", "0.0.0.0", "--queued"]
