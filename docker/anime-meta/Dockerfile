# Anime Meta (internal) — Stremio catalog+meta addon backed by local Yomi.
# Dependency-free Node server (node:http + global fetch only), so the
# runtime image is bare Alpine plus the Node binary copied out of the
# official image, same approach as docker/yomi/Dockerfile.

FROM node:24-alpine AS build
RUN apk add --no-cache git python3
WORKDIR /build
# Fribb anime-lists crosswalk, pinned by commit (owner-authorized;
# attribution in scripts/extract-crosswalk.js). Extracted to compact
# [mal, anilist, kitsu, anidb] tuples so runtime resolution stays local.
ARG FRIBB_REF=aeaaf9b5b1647be4aa20541b669c017d127d22a8
ARG OTAKU_REF=58f5e5799c3513fc047f308ce54c9c5435befed9
RUN git init fribb && cd fribb && git remote add origin https://github.com/Fribb/anime-lists.git && \
    git fetch --depth=1 origin "$FRIBB_REF" && git checkout --detach FETCH_HEAD && rm -rf .git
COPY scripts/extract-crosswalk.js ./extract-crosswalk.js
COPY scripts/merge-crosswalk.py ./merge-crosswalk.py
COPY data/crosswalk-edits.json ./crosswalk-edits.json
RUN git init otaku && cd otaku && git remote add origin https://github.com/Goldenfreddy0703/Otaku-Mappings.git && \
    git fetch --depth=1 origin "$OTAKU_REF" && git checkout --detach FETCH_HEAD && rm -rf .git
RUN node extract-crosswalk.js fribb/anime-list-full.json fribb-tuples.json \
    && python3 merge-crosswalk.py fribb-tuples.json otaku/anime_mappings.db crosswalk.json crosswalk-edits.json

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
COPY --from=build --chown=node:node /build/crosswalk.json ./src/data/crosswalk.json
COPY --chown=node:node data/crosswalk-edits.json ./src/data/crosswalk-edits.json

RUN install -d -o node -g node /app/data
USER node
EXPOSE 7006
VOLUME ["/app/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD node -e "fetch('http://127.0.0.1:'+(process.env.PORT||7006)+'/health').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"

CMD ["node", "src/server.js"]
