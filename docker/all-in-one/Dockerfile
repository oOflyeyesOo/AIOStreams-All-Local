FROM docker:29-dind

LABEL maintainer="oOflyeyesOo"
LABEL description="AIOStreams 100% Self-Hosted All-In-One Streaming Appliance Container"
LABEL org.opencontainers.image.url="http://localhost:8088"
LABEL port="8088"
LABEL virtual.port="8088"

ENV PORT=8088
ENV VIRTUAL_PORT=8088
ENV DOCKER_TLS_CERTDIR=""
ENV PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1

# Install runtime dependencies and compatibility drivers
RUN apk add --no-cache bash curl python3 && \
    (apk add --no-cache fuse-overlayfs || true)

WORKDIR /app

# Copy stack definitions and configuration files
COPY docker-compose.yml /app/docker-compose.yml
COPY .env.example /app/.env.example
COPY index.html /app/index.html
COPY dashboard.html /app/dashboard.html
COPY app.webmanifest /app/app.webmanifest
COPY assets/ /app/assets/
COPY setup.sh /app/setup.sh
COPY init/ /app/init/
COPY templates/ /app/templates/
COPY tools/ /app/tools/
COPY docker/ /app/docker/

# Copy entrypoint script
COPY docker/all-in-one/entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod +x /usr/local/bin/entrypoint.sh /app/setup.sh /app/docker/all-in-one/portal_server.py

# Expose all client and service ports
# 8088: Appliance Web Portal & Setup
# 3001: AIOStreams Super-Addon
# 4005: AIOMetadata
# 9039: Posters+
# 7000: BttrSubs Subtitles
# 7005: Anime Kitsu
# 8181: Zilean
# 9696: Prowlarr
EXPOSE 8088 3001 8086 4005 9039 7000 8000 7005 8181 9696

ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
