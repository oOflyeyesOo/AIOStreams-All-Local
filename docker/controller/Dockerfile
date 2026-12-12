FROM docker:29-cli
RUN apk add --no-cache python3
COPY docker/controller/controller.py /controller.py
COPY tools/release_manager.py /tools/release_manager.py
COPY tools/docker_transport.py /tools/docker_transport.py
COPY tools/usenet_config.py /tools/usenet_config.py
COPY tools/usenet_backbones.py /tools/usenet_backbones.py
COPY tools/env_secrets.py /tools/env_secrets.py
COPY init/service_inventory.py /init/service_inventory.py
ENTRYPOINT ["python3", "-u", "/controller.py"]
