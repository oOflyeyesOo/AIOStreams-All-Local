# Yomi — lean self-hosted Jikan v4-compatible API (Node + SQLite, single
# process, no Mongo/Typesense sidecars). Our fork of AN0NCER/kagami-api.
#
# Source is fetched from the fork at a pinned commit, mirroring how
# docker/anime-kitsu/Dockerfile pins its upstream ref. Review this pin
# when updating Yomi. Keep in sync with the yomi stage in
# docker/packaged/Dockerfile.
#
# The runtime image is bare Alpine plus the Node binary copied out of the
# official image (same approach as the fork's own Dockerfile) so no npm,
# corepack or native addons ship in the final layers.

FROM node:24-alpine AS build
RUN apk add --no-cache git
WORKDIR /src
ARG YOMI_REF=af2e8d099d2eb6855af1e6bc20f89169dbf9dad7
RUN git init . && git remote add origin https://github.com/oOflyeyesOo/yomi-api.git && \
    git fetch --depth=1 origin "$YOMI_REF" && git checkout --detach FETCH_HEAD && rm -rf .git
RUN --mount=type=cache,target=/root/.npm \
    npm ci --omit=dev --omit=optional --ignore-scripts

FROM alpine:3.22
LABEL org.opencontainers.image.title="yomi-api" \
      org.opencontainers.image.description="Self-hosted Jikan v4-compatible MyAnimeList API (Node + SQLite)" \
      org.opencontainers.image.source="https://github.com/oOflyeyesOo/yomi-api" \
      org.opencontainers.image.licenses="MIT"

# Node on musl needs these two shared libraries; nothing else is installed.
RUN apk add --no-cache libstdc++ libgcc \
 && addgroup -g 1000 node \
 && adduser -u 1000 -G node -s /sbin/nologin -D node

COPY --from=build /usr/local/bin/node /usr/local/bin/node
ENV NODE_ENV=production \
    PORT=8080 \
    DB_PATH=/app/data/cache.db \
    INDEXER_ENABLED=false
WORKDIR /app

COPY --from=build --chown=node:node /src/node_modules ./node_modules
COPY --from=build --chown=node:node /src/package.json ./
COPY --from=build --chown=node:node /src/src ./src
COPY --from=build --chown=node:node /src/public ./public

# Only the data volume needs to be writable; app files stay root-owned.
RUN install -d -o node -g node /app/data
USER node

VOLUME ["/app/data"]
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD node -e "fetch('http://127.0.0.1:'+(process.env.PORT||8080)+'/health').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"

CMD ["node", "src/server.js"]
