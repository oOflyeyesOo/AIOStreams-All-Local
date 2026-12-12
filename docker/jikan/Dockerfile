# Jikan REST API with the upstream worker-leak patch baked in:
# RepositoryQuery::filter()/search() must build a fresh query per request
# (queryable(true)) instead of reusing the RoadRunner worker's builder.
# Keep in sync with the jikan-api stage in docker/packaged/Dockerfile.
FROM ghcr.io/jikan-me/jikan-rest:v4.2.4
COPY RepositoryQuery.php /app/app/Support/RepositoryQuery.php
