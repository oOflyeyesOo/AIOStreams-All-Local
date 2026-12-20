# Deployment options

There are two supported ways to run the project:

1. **Source Compose** — clone the repository and build any local images. This is
   the simplest route for a personal installation; see the commands in the
   [README](README.md).
2. **Management-app Compose** — use the prebuilt
   [`compose.manager.yml`](compose.manager.yml) with Portainer, Dockge, or a
   similar Docker Compose stack editor.

Both use Docker Compose on a single Docker Engine. The manager file is not a
Swarm or Kubernetes manifest. Check that the published image architecture is
available for your host before choosing the prebuilt-image option.

## Management-app deployment

1. Create a new Compose stack and paste the full contents of `compose.manager.yml`.
2. Set `ADDON_PASSWORD` to a unique, strong value in the stack's environment.
3. Deploy the stack and open `http://YOUR-SERVER:8088` on a trusted network.
4. Enter provider details in the portal and select **Connect my stack**.
5. Copy the generated AIOStreams manifest URL into Stremio.

First startup can take several minutes while services initialize. Keep the stack
project name stable so the controller continues to manage the intended Compose
project. After changing environment settings or redeploying, use **Connect my
stack** to apply the saved configuration.

The manager file reads settings from the stack's environment:

| Setting | Default | Use |
| --- | --- | --- |
| `ADDON_PASSWORD` | Set this yourself | Portal and protected service access |
| `SECRET_KEY` | Set a unique random value | Signing and encryption across local services |
| `POSTGRES_PASSWORD` | Set a unique random value | Shared database authentication |
| `PROWLARR_API_KEY` | Set a unique random value | Prowlarr access from the stack |
| `PICTORIUM_ADMIN_TOKEN` | Set a unique random value (or leave empty to auto-generate) | Pictorium admin access |
| `BTTRSUBS_CONFIG_SECRET` | Set a unique random value (or leave empty to auto-generate) | BttrSubs per-config encryption |
| `AIO_IMAGE_TAG` | `latest` | Select the packaged component tag |
| `AIO_IMAGE_PREFIX` | `ghcr.io/ooflyeyesoo/aio-local` | Select the image namespace |
| `INTERNAL_BIND_IP` | `127.0.0.1` | Bind internal dashboards to a trusted LAN address when needed |
| `PORT_*` | Service-specific | Override a published host port if it conflicts |

Set unique secrets before the first deployment. For an existing stack, retain
its current secret values—especially `POSTGRES_PASSWORD` and `SECRET_KEY`—unless
you are deliberately rotating them with the required data migration.

The source checkout's `env-init` setup container does not run in a management
app. Set the password and internal secrets directly in the stack environment;
do not rely on the source preflight command to configure a remote stack editor.

Images are pulled from GitHub Container Registry. If a package is private for
your account, configure registry credentials with package read access. Do not
run a source deployment and a manager deployment on the same host with the
default ports.

The `controller` container mounts the Docker socket, and the `portal` communicates
with it over the internal `control-socket` volume; together they have significant
control over the Docker Engine. Keep portal access restricted. Do not expose
port `8088` publicly as part of player ingress.

The manager stack uses named volumes to retain configuration and service data.
Keep the same stack project and volumes when redeploying, and use the portal
backup controls before changing images. Removing containers is different from
deleting their volumes; deleting volumes erases the stored data.

## All-in-one Docker Compose

The repository also includes [`docker-compose.aio.yml`](docker-compose.aio.yml),
which runs the packaged appliance image through Docker Compose. From a checkout,
create the host `.env` before Compose reads it, then start the appliance:

```sh
SETUP_UID="$(id -u)" SETUP_GID="$(id -g)" docker compose -f compose.setup.yml --profile setup run --rm env-init
docker compose -f docker-compose.aio.yml up -d
```

On Windows, omit the `SETUP_UID`/`SETUP_GID` prefix. The preflight creates a
unique addon password and internal secrets in `.env`; keep this file private.
Before starting the appliance, edit `BASE_URL` and `AIOMETADATA_HOST` in `.env`
to the addresses your Stremio clients will use. For local-only access on the
same machine, use `http://localhost:3001` and `http://localhost:4005`.
Alternatively, set `ADDON_PASSWORD` in the environment before running Compose.
Do not make the preflight a dependency of the same `up` command, because Compose
reads `.env` before starting services.

## All-in-one Docker Run

The published image `ghcr.io/ooflyeyesoo/aiostreams-aio:latest` is a separate
packaging option, built from `docker/all-in-one/Dockerfile` and exercised by the
repository's Docker Run appliance test. It starts the full Compose service stack
inside one outer container using Docker-in-Docker; it is not an AIOStreams-only
container or an unprivileged replacement for the source stack.

This mode requires `--privileged` so the inner Docker daemon can run. Use it
only on a host where you accept that level of container access. The named volume
`aio-data` stores the appliance's settings and service data. The example command
maps the portal to loopback and publishes the two addon ports; keep the portal
private and firewall addon access as appropriate.

The image requires a non-default `ADDON_PASSWORD`. It generates missing
internal service secrets on first boot and stores them in `/data/.env` in the
persistent volume; existing non-empty values are retained. For a direct
`docker run`, pass `ADDON_PASSWORD` and the public URLs through container
environment settings, or use a private `--env-file`.

| Variable | Requirement |
| --- | --- |
| `AIO_ANIME_REPLICAS` | Optional: `0` by default; `1` enables the local Yomi anime metadata/API container |
| `AIO_TUNNEL_REPLICAS` | Optional: automatically `1` when `CLOUDFLARE_TUNNEL_TOKEN` is set, else `0` |
| `ADDON_PASSWORD` | Unique, strong password; do not use the default `admin` |
| `BASE_URL` | Public AIOStreams URL; use `http://localhost:3001` for local-only access |
| `AIOMETADATA_HOST` | Public metadata URL; use `http://localhost:4005` for local-only access |
| `AIO_ROOT_REDIRECT_TO_PLAYER` | Optional: `true` by default; redirects AIOStreams `/` to `/jellyfin/web/` |

`INTERNAL_BIND_IP` is set to `0.0.0.0` inside the appliance so its nested
services receive forwarded connections. The outer Docker port mappings control
host exposure. For direct Docker Run, the repository preflight is unnecessary
if you provide `ADDON_PASSWORD` as a container environment variable; the image
generates and persists the remaining internal secrets in `/data/.env`. The
all-in-one image does not create a host `.env`.

Set provider API keys later in the setup portal.
The Compose variant maps additional internal service ports to loopback by
default. For the Compose-managed appliance, see
[All-in-one Docker Compose](#all-in-one-docker-compose).

## Updates and data

For a source deployment, update the checkout and recreate the services:

```sh
git pull --ff-only
docker compose up -d --build
```

For a management-app deployment, pull/redeploy the chosen images using the same
stack and named volumes. In either case, back up first and apply configuration
again in the portal if requested. Do not delete Compose volumes when removing
or recreating containers unless you intend to erase application data.

See [Operations](docs/OPERATIONS.md) for backup and recovery guidance, and
[Compose services and optional replicas](COMPOSE.md) for source-stack details.
