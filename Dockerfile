# Build the web app, then serve it and the API from one Python image
FROM node:20-slim AS web
WORKDIR /web
COPY web/package*.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
COPY --from=web /web/dist ./web/dist
ENV PORT=8000
CMD ["sh", "-c", "uvicorn assetlens.api:app --host 0.0.0.0 --port ${PORT}"]
