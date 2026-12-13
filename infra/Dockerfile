# One image for the API, the worker, the migrations and the simulator. The command decides the role.
FROM node:22-slim AS web
WORKDIR /web
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY apps/web ./
RUN npm run build

FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.lock pyproject.toml ./
RUN pip install --no-cache-dir -r requirements.lock
COPY contracts contracts
COPY apps/api apps/api
COPY services services
COPY tools/simulator tools/simulator
COPY tools/dev.py tools/dev.py
RUN pip install --no-cache-dir --no-deps -e .
COPY --from=web /web/dist apps/web/dist
RUN useradd --uid 1000 hivescale && mkdir .local && chown hivescale .local
USER hivescale
EXPOSE 8000
# Migrations, worker and API together, for a single free web service. See hivescale/serve.py.
CMD ["hivescale-serve"]
