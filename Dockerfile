FROM python:3.11-slim AS python_dependencies
WORKDIR /build/ferruledesk
COPY requirements.lock ./
COPY .wheelhouse /opt/wheels
RUN if find /opt/wheels -name '*.whl' | grep -q .; then python -m pip install --no-index --find-links=/opt/wheels -r requirements.lock; else python -m pip install --no-cache-dir -r requirements.lock; fi && python -m pip check

FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 FERRULEDESK_DATA=/data PORT=8080 OPENBLAS_NUM_THREADS=1
WORKDIR /opt/ferruledesk
COPY --from=python_dependencies /usr/local/lib/python3.11/site-packages /usr/local/lib/python3.11/site-packages
COPY ferruledesk ferruledesk
COPY static static
RUN install -d -m 0755 /data
EXPOSE 8080
HEALTHCHECK --interval=8s --timeout=3s --start-period=6s CMD ["python","-c","import urllib.request; urllib.request.urlopen('http://127.0.0.1:' + __import__('os').environ.get('FERRULEDESK_PORT', '8080') + '/health', timeout=2)"]
CMD ["python","-m","ferruledesk.web"]
