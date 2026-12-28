FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_DISABLE_PIP_VERSION_CHECK=1
COPY infra/linux.lock /opt/linux.lock
RUN python -m pip install --no-cache-dir --only-binary=:all: --require-hashes -r /opt/linux.lock && python -m pip check
WORKDIR /srv/backend
COPY backend/src/ src/
COPY backend/alembic/ alembic/
COPY backend/alembic.ini ./
COPY cli/src/ /srv/cli/src/
COPY tools/wms-ops/system_init.py tools/wms-ops/duty_worker.py /srv/tools/wms-ops/
COPY infra/launch.py /srv/
COPY web/dist/ /srv/web/dist/
ENV PYTHONPATH=/srv/backend/src:/srv/cli/src FFWMS_WEB_DIST=/srv/web/dist FFWMS_ENVIRONMENT=production FFWMS_AUTH=database
RUN test -s /srv/web/dist/index.html && FFWMS_ENVIRONMENT=development python -c 'import factoryflow.main, ffwms.client, psycopg'
RUN install -d -o 10001 -g 10001 -m 0700 /run/secrets
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=20s --timeout=5s --start-period=20s --retries=3 CMD ["python","/srv/launch.py","check"]
ENTRYPOINT ["python","/srv/launch.py"]
CMD ["serve"]
