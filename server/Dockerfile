FROM python:3.13-slim-bookworm

WORKDIR /server
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN useradd --system --uid 10001 applewrapped
USER applewrapped

EXPOSE 8080
# The server only listens once the database layout is ready
HEALTHCHECK --interval=30s --timeout=5s --start-period=120s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8080/api/v1/health', timeout=4)"]
ENTRYPOINT ["python", "main.py"]
