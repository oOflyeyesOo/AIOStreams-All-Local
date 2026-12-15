# Documentation

Start with the guide that matches what you want to do:

## Install and configure

- [Deployment options](../DEPLOYMENT.md) — source install or management-app stack
- [Deployment choices](DEPLOYMENT-MATRIX.md) — compare source, packaged, and pinned bundles
- [Compose services and ports](../COMPOSE.md) — service roles, optional replicas, and ports
- [Anime options](ANIME-AND-PROFILES.md) — optional anime metadata and services

## Run and maintain

- [Operations](OPERATIONS.md) — security, backups, updates, and troubleshooting
- [Updating an existing LXC install](LXC-UPDATE-RUNBOOK.md) — move an older LXC stack to the redesign branch
- [Remote access](CLOUDFLARE-AND-WEB-PLAYER.md) — tunnel and reverse-proxy basics
- [Zilean tuning](ZILEAN-TUNING.md) — background-import controls

## Understand and measure

- [Streaming flow](STREAMING-PATH.md) — how requests move through the stack
- [Benchmarking](BENCHMARKING.md) — bounded local tests and provider-safety limits
- [Immutable release bundles](IMMUTABLE-RELEASES.md) — advanced packaged upgrades

## Historical notes and validation

Maintainer roadmaps, implementation reviews, and dated validation records are
archived below. They are historical engineering notes, not a current inventory
of user-facing applications or a guarantee of support for every upstream
integration.

- Archived roadmaps and reviews:
  - [Copilot roadmap](archive/COPILOT-ROADMAP.md)
  - [Development roadmap](archive/DEVELOPMENT-ROADMAP.md)
  - [Portal roadmap](archive/PORTAL-ROADMAP.md)
  - [Preset apply review](archive/PRESET-APPLY-REVIEW.md)
- Validation reports:
  - [Feature validation](validation/FEATURE-VALIDATION.md)
  - [Optional sources validation](validation/OPTIONAL-SOURCES-VALIDATION.md)
  - [Release validation](validation/RELEASE-VALIDATION.md)
  - [Routing validation](validation/ROUTING-VALIDATION.md)
  - [Key cleanup record](validation/KEY-CLEANUP.json)
