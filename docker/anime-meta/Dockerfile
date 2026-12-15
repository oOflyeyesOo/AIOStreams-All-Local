# Anime Meta (internal) — Stremio catalog+meta addon backed by local Yomi.
# Dependency-free Node server (node:http + global fetch only), so the
# runtime image is bare Alpine plus the Node binary copied out of the
# official image, same approach as docker/yomi/Dockerfile.

FROM node:24-alpine AS build
# No dependencies to install; this stage only provides the node binary.

FROM alpine:3.22
LABEL org.opencontainers.image.title="anime-meta" \
      org.opencontainers.image.description="Internal Yomi-backed anime catalog/meta addon for AIOStreams" \
      org.opencontainers.image.licenses="MIT"

RUN apk add --no-cache libstdc++ libgcc \
 && addgroup -g 1000 node \
 && adduser -u 1000 -G node -s /sbin/nologin -D node

COPY --from=build /usr/local/bin/node /usr/local/bin/node
ENV NODE_ENV=production \
    PORT=7006 \
    YOMI_BASE_URL=http://jikan-api:8080/v4
WORKDIR /app

COPY --chown=node:node src ./src

USER node
EXPOSE 7006

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD node -e "fetch('http://127.0.0.1:'+(process.env.PORT||7006)+'/health').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"

CMD ["node", "src/server.js"]
