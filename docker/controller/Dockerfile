# syntax=docker/dockerfile:1
FROM docker:29-cli AS docker-cli
FROM python:3.15-alpine
ENV PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
RUN apk add --no-cache ca-certificates
COPY --from=docker-cli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=docker-cli /usr/local/libexec/docker/cli-plugins/docker-compose /usr/local/libexec/docker/cli-plugins/docker-compose
COPY --from=docker-cli /usr/local/libexec/docker/cli-plugins/docker-buildx /usr/local/libexec/docker/cli-plugins/docker-buildx
COPY docker/controller/controller.py /controller.py
COPY tools/release_manager.py /tools/release_manager.py
COPY tools/docker_transport.py /tools/docker_transport.py
COPY tools/usenet_config.py /tools/usenet_config.py
COPY tools/usenet_backbones.py /tools/usenet_backbones.py
COPY tools/env_secrets.py /tools/env_secrets.py
COPY init/service_inventory.py /init/service_inventory.py
ENTRYPOINT ["python3", "-u", "/controller.py"]
