FROM ghcr.io/astral-sh/uv:0.11.14@sha256:1025398289b62de8269e70c45b91ffa37c373f38118d7da036fb8bb8efc85d97 AS uv
FROM mwader/static-ffmpeg:7.1@sha256:a8090df5f5608daef387e1b2e93b98aaacb4d92153ad904e7d715c725724fca4 AS ffmpeg

FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy
WORKDIR /workspace
COPY --from=uv /uv /uvx /bin/
COPY apps/api/pyproject.toml apps/api/uv.lock apps/api/
RUN uv sync --project apps/api --frozen --no-dev --no-install-project
COPY config/product-identity.json config/product-identity.json
COPY apps/api apps/api
COPY migrations migrations
COPY tools/ops tools/ops
RUN uv sync --project apps/api --frozen --no-dev
ENV FONTCONFIG_PATH=/etc/fonts \
    FONTCONFIG_FILE=/etc/fonts/fonts.conf
RUN apt-get update \
    && apt-get install -y --no-install-recommends fontconfig fonts-noto-cjk \
    && rm -rf /var/lib/apt/lists/* \
    && fc-cache -fv \
    && test -n "$(fc-list :lang=zh)" \
    && fc-list :lang=zh family | grep -Fq "Noto Sans CJK SC"
COPY --from=ffmpeg /ffmpeg /usr/local/bin/ffmpeg
COPY --from=ffmpeg /ffprobe /usr/local/bin/ffprobe
RUN ffmpeg -version >/dev/null && ffprobe -version >/dev/null
RUN groupadd --system app && useradd --system --gid app --home-dir /nonexistent app \
    && mkdir -p /workspace/outputs \
    && chown -R app:app /workspace
ENV PATH="/workspace/apps/api/.venv/bin:${PATH}"
USER app
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--app-dir", "apps/api", "--host", "0.0.0.0", "--port", "8000"]
