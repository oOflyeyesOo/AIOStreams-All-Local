# Images used by compose.manager.yml. No checkout or host-side build is needed.
FROM python:3.15-alpine AS portal
ENV PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY index.html dashboard.html .env.example compose.manager.yml /opt/aio/
COPY assets /opt/aio/assets
COPY templates /opt/aio/templates
COPY init /opt/aio/init
COPY tools /opt/aio/tools
COPY docker/all-in-one/portal_server.py /usr/local/lib/aio/portal_server.py
COPY docker/packaged/portal_entrypoint.py /usr/local/lib/aio/entrypoint.py
ENTRYPOINT ["python3", "-u", "/usr/local/lib/aio/entrypoint.py"]

FROM docker:29-cli AS docker-cli
FROM python:3.15-alpine AS controller
ENV PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
RUN apk add --no-cache ca-certificates
COPY --from=docker-cli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=docker-cli /usr/local/libexec/docker/cli-plugins/docker-compose /usr/local/libexec/docker/cli-plugins/docker-compose
COPY docker/controller/controller.py /controller.py
COPY tools/release_manager.py /tools/release_manager.py
COPY tools/docker_transport.py /tools/docker_transport.py
COPY tools/usenet_config.py /tools/usenet_config.py
COPY tools/usenet_backbones.py /tools/usenet_backbones.py
COPY tools/env_secrets.py /tools/env_secrets.py
COPY init/service_inventory.py /init/service_inventory.py
ENTRYPOINT ["python3", "-u", "/controller.py"]

FROM ghcr.io/viren070/aiostreams:v2.39.1 AS aiostreams
COPY docker/aiostreams/entrypoint.sh /entrypoint.sh
COPY docker/aiostreams/wait-for-prowlarr.js /wait-for-prowlarr.js
COPY templates/builtin /app/resources/templates

FROM python:3.15-alpine AS bootstrap
ENV PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
COPY init/bootstrap /init
COPY tools/usenet_config.py /init/tools/usenet_config.py
COPY tools/usenet_backbones.py /init/tools/usenet_backbones.py
COPY tools/env_secrets.py /init/tools/env_secrets.py
COPY init/service_inventory.py /init/service_inventory.py
COPY templates /templates
COPY tests/check_stack.py tests/check_streams.py tests/check_playback.py /

# Slim patched Jikan REST API (upstream worker-leak fix baked in), built
# from pinned upstream source on Alpine. Keep in sync with
# docker/jikan/Dockerfile, which builds the same image for the source stack.
FROM docker.io/spiralscout/roadrunner:2.12.3 AS jikan-roadrunner
FROM docker.io/composer:2.6.6 AS jikan-composer-bin
FROM docker.io/mlocati/php-extension-installer:2.1.77 AS jikan-php-ext-installer

FROM php:8.1-alpine AS jikan-builder
ARG JIKAN_REST_REF=v4.2.4
ARG JIKAN_REST_SHA=2fa3958ad97684f74faa61728ba62e70e2149d0a
COPY --from=jikan-composer-bin /usr/bin/composer /usr/bin/composer
COPY --from=jikan-php-ext-installer /usr/bin/install-php-extensions /usr/local/bin/
RUN apk add --no-cache git \
    && install-php-extensions intl mbstring mongodb-1.17.1 redis opcache sockets pcntl zip
RUN git clone --depth 1 --branch "${JIKAN_REST_REF}" \
        https://github.com/jikan-me/jikan-rest.git /src \
    && test "$(git -C /src rev-parse HEAD)" = "${JIKAN_REST_SHA}"
WORKDIR /src
RUN composer install --no-dev --no-cache --no-autoloader --no-scripts --prefer-dist --no-ansi --no-interaction \
    && composer dump-autoload --optimize --no-dev --no-ansi

FROM php:8.1-alpine AS jikan-api
COPY --from=jikan-php-ext-installer /usr/bin/install-php-extensions /usr/local/bin/
ARG TARGETARCH
RUN install-php-extensions intl mbstring mongodb-1.17.1 redis opcache sockets pcntl \
    && apk add --no-cache bash curl ca-certificates \
    && curl -fsSL "https://github.com/aptible/supercronic/releases/download/v0.1.12/supercronic-linux-${TARGETARCH}" \
        -o /usr/bin/supercronic \
    && chmod +x /usr/bin/supercronic \
    && mkdir /etc/supercronic \
    && echo '*/1 * * * * php /app/artisan schedule:run' > /etc/supercronic/laravel \
    && echo -e "\nopcache.enable=1\nopcache.enable_cli=1\nopcache.jit_buffer_size=32M\nopcache.jit=1235" \
        >> "${PHP_INI_DIR}/conf.d/docker-php-ext-opcache.ini" \
    && addgroup -g 10001 jikanapi \
    && adduser -D -u 10001 -G jikanapi -s /sbin/nologin -H jikanapi \
    && mkdir -p /app /var/run/rr \
    && chown -R jikanapi:jikanapi /app /var/run/rr /etc/supercronic/laravel \
    && chmod -R 777 /var/run/rr \
    && rm /usr/local/bin/install-php-extensions

COPY --from=jikan-roadrunner /usr/bin/rr /usr/bin/rr
COPY --from=jikan-builder --chown=jikanapi:jikanapi /src /app
COPY docker/jikan/RepositoryQuery.php /app/app/Support/RepositoryQuery.php
RUN chown -R jikanapi:jikanapi /app \
    && chmod +x /app/docker-entrypoint.php /app/docker-entrypoint.sh

USER jikanapi:jikanapi
WORKDIR /app

EXPOSE 8080
EXPOSE 2114

HEALTHCHECK CMD curl --fail "http://localhost:2114/health?plugin=http" || exit 1

ENTRYPOINT ["/app/docker-entrypoint.sh"]


