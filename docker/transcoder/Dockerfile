FROM node:22-alpine

RUN apk add --no-cache ffmpeg wget \
    && mkdir -p /app /tmp/transcode-cache \
    && chown -R node:node /app /tmp/transcode-cache

WORKDIR /app
COPY --chown=node:node docker/transcoder/codec_policy.js /app/codec_policy.js
COPY --chown=node:node docker/transcoder/server.js /app/server.js

USER node
EXPOSE 3001

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
    CMD wget -qO- http://127.0.0.1:3001/health >/dev/null 2>&1 || exit 1

CMD ["node", "/app/server.js"]
