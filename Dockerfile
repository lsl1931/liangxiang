FROM python:3.12-slim-bookworm

LABEL org.opencontainers.image.title="亮相 · 网页展示资料预览平台" \
      org.opencontainers.image.description="上传前体检、可分享预览、二维码、暂停恢复与删除资料" \
      org.opencontainers.image.licenses="PolyForm-Noncommercial-1.0.0" \
      org.opencontainers.image.source="https://github.com/lsl1931/liangxiang"

# All program files are owned by root; only the bind-mounted /data is writable.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONUTF8=1 \
    LIANGXIANG_DATA_DIR=/data \
    LIANGXIANG_ADMIN_HOST=0.0.0.0 \
    LIANGXIANG_ADMIN_PORT=8787 \
    LIANGXIANG_PUBLIC_HOST=0.0.0.0 \
    LIANGXIANG_PUBLIC_PORT=8788

RUN groupadd --gid 10001 liangxiang \
    && useradd --uid 10001 --gid 10001 \
        --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin liangxiang \
    && install -d -m 0750 -o 10001 -g 10001 /data

WORKDIR /app
COPY --chown=root:root run.py ./
COPY --chown=root:root app ./app
COPY --chown=root:root web ./web
COPY --chown=root:root vendor ./vendor
COPY --chown=root:root deploy/healthcheck.py ./deploy/healthcheck.py

USER 10001:10001

EXPOSE 8787 8788
VOLUME ["/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=8s --retries=3 \
    CMD ["python", "/app/deploy/healthcheck.py"]

STOPSIGNAL SIGTERM
CMD ["python", "run.py", "serve"]
