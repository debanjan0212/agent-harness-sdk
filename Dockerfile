# Incident Commander: the reference product built on agent-harness-sdk.
FROM python:3.15-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
# Debian security fixes published after the base image was built
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY agent_harness_sdk ./agent_harness_sdk
# pip is only needed to install. Removing it also removes the old urllib3, msgpack and setuptools it vendors.
RUN pip install ".[server,mcp]" && pip uninstall -y pip
COPY examples/incident_commander ./incident_commander
RUN useradd -r -u 10001 app && mkdir /data && chown app /data
USER 10001
# HOST=0.0.0.0 so the port is reachable from outside the container; the server then requires IC_API_TOKEN
ENV IC_DB=/data/incidents.db LOG_FORMAT=json LOG_LEVEL=INFO PORT=8080 HOST=0.0.0.0
EXPOSE 8080
HEALTHCHECK CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8080/healthz')"
CMD ["python", "-m", "incident_commander", "serve"]
