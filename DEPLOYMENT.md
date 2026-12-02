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
