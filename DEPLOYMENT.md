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
| `AIO_IMAGE_TAG` | `latest` | Select the packaged component tag |
| `AIO_IMAGE_PREFIX` | `ghcr.io/ooflyeyesoo/aio-local` | Select the image namespace |
| `INTERNAL_BIND_IP` | `127.0.0.1` | Bind internal dashboards to a trusted LAN address when needed |
| `PORT_*` | Service-specific | Override a published host port if it conflicts |

Images are pulled from GitHub Container Registry. If a package is private for
your account, configure registry credentials with package read access. Do not
run a source deployment and a manager deployment on the same host with the
default ports.

The portal and controller mount the Docker socket and therefore have significant
control over the Docker Engine. Keep portal access restricted. Do not expose
port `8088` publicly as part of player ingress.

The manager stack uses named volumes to retain configuration and service data.
Keep the same stack project and volumes when redeploying, and use the portal
backup controls before changing images. Removing containers is different from
deleting their volumes; deleting volumes erases the stored data.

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

Docker Compose reads `.env` before it starts a container, so a service cannot
generate that host file for the same Compose invocation. The all-in-one image
copies its template into the persistent volume as `/data/.env`, but does not
generate fresh cryptographic values. For a manually created, private `.env`
used with `docker run --env-file .env`, set at least these values:

| Variable | Requirement |
| --- | --- |
| `COMPOSE_PROFILES` | `core` for the standard service set |
| `INTERNAL_BIND_IP` | `0.0.0.0` inside the appliance so its nested services accept forwarded connections |
| `ADDON_PASSWORD` | Unique, strong password; do not use the default `admin` |
| `SECRET_KEY` | Unique random value; keep it stable across restarts |
| `POSTGRES_PASSWORD` | Unique random database password |
| `PROWLARR_API_KEY` | Unique random key |
| `POSTERSPLUS_ACCESS_KEY` | Unique random key |
| `STREMTHRU_AUTH` | Unique random value |

If you do not want a host `.env`, supply the same values through Docker's
container environment settings instead. That passes configuration into the
appliance; it does not generate or rotate secrets. Avoid placing literal
secrets in shell command history.

Set provider API keys later in the setup portal. The source `setup.sh` and
`setup.ps1` generate these internal values automatically; Docker Run does not.
You may also deploy the same appliance through
[`docker-compose.aio.yml`](docker-compose.aio.yml), which maps additional
internal service ports to loopback by default.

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
[Compose services and profiles](COMPOSE.md) for source-stack details.
