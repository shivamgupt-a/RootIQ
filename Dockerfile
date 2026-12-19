FROM node:24-bookworm-slim AS ui
WORKDIR /build/dashboard
COPY dashboard/package.json dashboard/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY dashboard/index.html dashboard/tsconfig.json ./
COPY dashboard/src ./src
COPY configs/online_boutique_topology.json /build/configs/online_boutique_topology.json
RUN npm run build

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 OPENBLAS_NUM_THREADS=1
WORKDIR /app
COPY requirements-lock.txt requirements-api.txt ./
RUN python -m pip install --no-cache-dir -c requirements-lock.txt -r requirements-api.txt numpy pandas \
    && python -m pip check
COPY src/rootiq ./rootiq
COPY --from=ui /build/dashboard/dist ./dashboard/dist
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=4s --start-period=15s --retries=3 \
  CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8000/health', timeout=3).close()"]
ENTRYPOINT ["python", "-m", "uvicorn", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
CMD ["rootiq.api:analysis_app"]
