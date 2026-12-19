# Run from the directory containing azure.yaml with linux/amd64.
# BuildKit is used to keep the wheels and build metadata out of the final image.
FROM python:3.12-slim AS wheels
WORKDIR /stage
COPY prepare_wheels.py requirements.lock ./
COPY wheelhouse/ wheelhouse/
RUN python prepare_wheels.py

FROM python:3.12-slim
ENV PYTHONNOUSERSITE=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:${PATH}"
WORKDIR /app
RUN test "$(dpkg --print-architecture)" = amd64 \
    && test -s /etc/ssl/certs/ca-certificates.crt \
    && test -x /bin/bash \
    && python -m venv /opt/venv \
    && useradd --create-home --uid 10001 agent

RUN --mount=type=bind,from=wheels,source=/stage/wheelhouse,target=/wheels,ro \
    cd /wheels && /opt/venv/bin/python -m pip install --no-cache-dir --no-index --require-hashes -r local.lock
COPY pyproject.toml ./
COPY dupgt_agent/ dupgt_agent/
RUN /opt/venv/bin/python -m pip install --no-cache-dir --no-index --no-build-isolation --no-deps . \
    && /opt/venv/bin/python -m pip check

COPY hosted/ hosted/
COPY examples/demo/ examples/demo/
COPY recommend AGENTS.md smoke.py demo.py check_scores.py ./
RUN chmod -R a+rX /app && chmod 755 /app/recommend
ENV HOME=/home/agent
USER 10001
EXPOSE 8088
CMD ["/opt/venv/bin/python", "-m", "hosted.app"]
