# syntax=docker/dockerfile:1
FROM docker:29-cli
WORKDIR /workspace
RUN apk add --no-cache python3 py3-yaml
COPY tools/release_manager.py /opt/aio/release_manager.py
ENTRYPOINT ["python3", "/opt/aio/release_manager.py"]
