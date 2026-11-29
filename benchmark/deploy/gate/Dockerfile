# The password page in front of the demo and its status page (gate.py): Python's standard library and the base image's
# libcrypt (bcrypt), nothing installed. The same base as the monitor's image, so its layers are on the server already.
# Build from this folder: docker build -t spot-demo/gate:<sha> deploy/gate (../build.sh does it).
FROM python:3.12-slim
WORKDIR /app
COPY gate.py spot-logo.svg spot-icon.svg spot-status-logo.svg spot-status-icon.svg inter-latin.woff2 OFL-Inter.txt ./
USER 10001:10001
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=2)"]
CMD ["python", "-I", "/app/gate.py"]
