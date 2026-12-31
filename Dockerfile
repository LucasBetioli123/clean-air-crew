FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 CREWAI_TELEMETRY_OPT_OUT=true OTEL_SDK_DISABLED=true HOME=/tmp
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY src ./src
ENV PYTHONPATH=/app/src
USER 10001
ENTRYPOINT ["python", "-m", "clean_air.cli"]
