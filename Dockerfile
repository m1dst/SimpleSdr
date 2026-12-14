# syntax=docker/dockerfile:1
# SimpleSdr: multi-arch (linux/amd64, linux/arm64, linux/arm/v7)

# ---- build wheels (compilers only live in this stage; needed where no binary wheels exist, e.g. armv7)
FROM python:3.12-slim-bookworm AS build
RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip wheel --no-cache-dir --wheel-dir /wheels .

# ---- runtime
FROM python:3.12-slim-bookworm
RUN apt-get update \
 && apt-get install -y --no-install-recommends lame \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --system --uid 10001 --home-dir /nonexistent --shell /usr/sbin/nologin simplesdr
COPY --from=build /wheels /wheels
RUN pip install --no-cache-dir --no-index --find-links=/wheels simplesdr && rm -rf /wheels

ENV PYTHONUNBUFFERED=1 \
    PORT=8080 \
    OWRX_DATA_DIR=/owrx/data \
    OWRX_ETC_DIR=/owrx/etc
USER simplesdr
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import os,urllib.request;urllib.request.urlopen('http://127.0.0.1:%s/healthz' % os.environ.get('PORT','8080'), timeout=4)" || exit 1
CMD ["python", "-m", "simplesdr"]
