FROM python:3.14-slim

LABEL org.opencontainers.image.source="https://github.com/trevnologies/calendar-reformat" \
      org.opencontainers.image.description="iCal proxy that reformats long multi-day events into all-day banners for iOS Calendar"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_ROOT_USER_ACTION=ignore

# Pull in Debian security fixes released after the base image was published.
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --require-hashes -r requirements.txt

# pip is not needed at runtime; removing it shrinks the attack/CVE surface.
RUN pip uninstall -y pip \
    && useradd --system --no-create-home --uid 10001 app

COPY --chmod=0444 calendar-reformat.py /app/calendar-reformat.py

USER 10001
EXPOSE 8080

HEALTHCHECK --interval=60s --timeout=10s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8080/healthz',timeout=5)"]

CMD ["python", "/app/calendar-reformat.py"]
