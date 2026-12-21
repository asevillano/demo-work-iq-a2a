# Orquestador Work IQ A2A (caso 2) para Azure Container Apps. Se construye con infra\deploy.ps1 (az acr build).
FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY workiq ./workiq
COPY orquestador ./orquestador
RUN useradd --uid 10001 app
USER app
EXPOSE 8000
# --proxy-headers: detrás de la entrada de Container Apps la petición llega como http.
CMD ["uvicorn", "orquestador.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
