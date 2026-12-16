# syntax=docker/dockerfile:1
# Slim Jikan REST API (v4.2.4) with the upstream worker-leak patch baked in:
# RepositoryQuery::filter()/search() must build a fresh query per request
# (queryable(true)) instead of reusing the RoadRunner worker's builder.
#
# Multi-stage build from the pinned upstream source on Alpine — replaces the
# old `FROM ghcr.io/jikan-me/jikan-rest:v4.2.4` (969MB Debian + disabled
# xdebug + git/wget/unzip in the runtime image). Runtime keeps only:
# php:8.1-alpine, the extensions upstream installs (minus xdebug), bash
# (entrypoint.sh), curl (healthcheck), RoadRunner, supercronic.
# Keep in sync with the jikan-api stage in docker/packaged/Dockerfile.

FROM docker.io/spiralscout/roadrunner:2.12.3 AS roadrunner
FROM docker.io/composer:2.6.6 AS composer-bin
FROM docker.io/mlocati/php-extension-installer:2.1.77 AS php-ext-installer

FROM php:8.1-alpine AS builder
ARG JIKAN_REST_REF=v4.2.4
ARG JIKAN_REST_SHA=2fa3958ad97684f74faa61728ba62e70e2149d0a
COPY --from=composer-bin /usr/bin/composer /usr/bin/composer
COPY --from=php-ext-installer /usr/bin/install-php-extensions /usr/local/bin/
RUN apk add --no-cache git \
    && install-php-extensions intl mbstring mongodb-1.17.1 redis opcache sockets pcntl zip
RUN git clone --depth 1 --branch "${JIKAN_REST_REF}" \
        https://github.com/jikan-me/jikan-rest.git /src \
    && test "$(git -C /src rev-parse HEAD)" = "${JIKAN_REST_SHA}"
WORKDIR /src
RUN composer install --no-dev --no-cache --no-autoloader --no-scripts --prefer-dist --no-ansi --no-interaction \
    && composer dump-autoload --optimize --no-dev --no-ansi

FROM php:8.1-alpine AS runtime
WORKDIR /app
COPY --from=php-ext-installer /usr/bin/install-php-extensions /usr/local/bin/
ARG TARGETARCH
RUN install-php-extensions intl mbstring mongodb-1.17.1 redis opcache sockets pcntl \
    && apk add --no-cache bash curl ca-certificates \
    && case "${TARGETARCH}" in \
         amd64) SUPERCRONIC_SHA256="8d3a575654a6c93524c410ae06f681a3507ca5913627fa92c7086fd140fa12ce" ;; \
         arm64) SUPERCRONIC_SHA256="567e9037db55d89e2e8dee4742d8a6b69074e4aaa2ae3aef9c734f1ae66eb649" ;; \
         *) echo "Unsupported TARGETARCH: ${TARGETARCH}" >&2; exit 1 ;; \
       esac \
    && curl -fsSL "https://github.com/aptible/supercronic/releases/download/v0.1.12/supercronic-linux-${TARGETARCH}" \
        -o /usr/bin/supercronic \
    && echo "${SUPERCRONIC_SHA256}  /usr/bin/supercronic" | sha256sum -c - \
    && chmod +x /usr/bin/supercronic \
    && mkdir /etc/supercronic \
    && echo '*/1 * * * * php /app/artisan schedule:run' > /etc/supercronic/laravel \
    && echo -e "\nopcache.enable=1\nopcache.enable_cli=1\nopcache.jit_buffer_size=32M\nopcache.jit=1235" \
        >> "${PHP_INI_DIR}/conf.d/docker-php-ext-opcache.ini" \
    && addgroup -g 10001 jikanapi \
    && adduser -D -u 10001 -G jikanapi -s /sbin/nologin -H jikanapi \
    && mkdir -p /app /var/run/rr \
    && chown -R jikanapi:jikanapi /app /var/run/rr /etc/supercronic/laravel \
    && chmod 775 /var/run/rr \
    && rm /usr/local/bin/install-php-extensions

COPY --from=roadrunner /usr/bin/rr /usr/bin/rr
COPY --from=builder --chown=jikanapi:jikanapi /src /app
COPY --chown=jikanapi:jikanapi RepositoryQuery.php /app/app/Support/RepositoryQuery.php
RUN chmod +x /app/docker-entrypoint.php /app/docker-entrypoint.sh

USER jikanapi:jikanapi

EXPOSE 8080
EXPOSE 2114

HEALTHCHECK CMD curl --fail "http://localhost:2114/health?plugin=http" || exit 1

ENTRYPOINT ["/app/docker-entrypoint.sh"]
