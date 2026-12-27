#!/bin/bash
set -e

echo "=================================================================="
echo "    AIOStreams 100% Self-Hosted All-In-One Streaming Appliance    "
echo "=================================================================="

# Disable TLS generation inside dind to prevent "sed: write error" in LXC/nested environments
export DOCKER_TLS_CERTDIR=""
export PYTHONUNBUFFERED=1
# The early portal is status-only. The functional portal runs on the Compose network.
export AIO_STARTUP_ONLY=true

# 1. Setup persistent storage & runtime directories
mkdir -p /data/aiostreams \
         /data/prowlarr \
         /data/bttrsubs \
         /data/redis \
         /data/postgres \
         /data/aiometadata \
         /data/lumiere-db \
         /var/log \
         /etc/docker \
         /etc/containerd \
         /var/lib/docker

[ -f /app/init/postgres/init-databases.sh ] && chmod +x /app/init/postgres/init-databases.sh 2>/dev/null || true

# Link /app/data to /data if external volume mounted to /data
if [ -d "/data" ]; then
    if [ -L "/app/data" ] || [ ! -e "/app/data" ]; then
        rm -f /app/data 2>/dev/null || true
        ln -s /data /app/data
    elif [ -d "/app/data" ] && [ -z "$(ls -A /app/data 2>/dev/null)" ]; then
        rmdir /app/data 2>/dev/null && ln -s /data /app/data || true
    fi
fi

# Prepare persistent configuration and unique internal secrets before exposing
# the status portal or starting services.
python3 /app/docker/all-in-one/prepare_env.py

# Internal portal/controller processes inherit this shell's environment;
# share the control token prepare_env generated into the env file.
if [ -z "${AIO_CONTROL_TOKEN:-}" ] && [ -f /app/.env ]; then
    AIO_CONTROL_TOKEN="$(sed -n 's/^AIO_CONTROL_TOKEN=//p' /app/.env | head -n 1 | tr -d "\"'")"
    export AIO_CONTROL_TOKEN
fi

# 2. Prevent containerd 10-second hang on ZFS in Proxmox LXC containers
# In LXC on ZFS, containerd attempts to query /dev/zfs which hangs for 10s,
# causing dockerd's internal healthcheck to timeout ("timeout waiting for containerd").
cat <<'EOF' > /etc/containerd/config.toml
version = 2
disabled_plugins = [
  "io.containerd.snapshotter.v1.zfs",
  "io.containerd.snapshotter.v1.aufs",
  "io.containerd.snapshotter.v1.btrfs",
  "io.containerd.snapshotter.v1.devmapper",
  "io.containerd.snapshotter.v1.blockfile"
]
EOF

# Mask any zfs binary so containerd probes return immediately (<0.001s)
for zpath in /usr/sbin/zfs /sbin/zfs /usr/bin/zfs /bin/zfs $(which -a zfs 2>/dev/null || true); do
    if [ -e "$zpath" ] || [ "$zpath" = "/usr/sbin/zfs" ]; then
        mkdir -p "$(dirname "$zpath")"
        cat <<'EOF' > "$zpath"
#!/bin/sh
exit 1
EOF
        chmod +x "$zpath" 2>/dev/null || true
    fi
done

# Clean any stale sockets/pid files from previous container restarts
rm -f /var/run/docker.pid \
      /var/run/docker/containerd/containerd.pid \
      /var/run/docker/containerd/containerd.sock \
      /var/run/containerd/containerd.sock \
      /run/docker.pid \
      /run/containerd/containerd.sock 2>/dev/null || true

# 3. Launch Appliance Web Portal on port 8088 FIRST
echo "[1/4] Starting built-in Appliance Web Portal & Setup on port 8088..."
python3 -u /app/docker/all-in-one/portal_server.py > /var/log/portal_server.log 2>&1 &
PORTAL_PID=$!
sleep 1
if kill -0 $PORTAL_PID 2>/dev/null; then
    echo "      Appliance Web Portal running on port 8088 (PID: $PORTAL_PID)."
else
    echo "[!] Portal server failed to start. View /var/log/portal_server.log:"
    cat /var/log/portal_server.log 2>/dev/null || true
fi

# 4. Launch internal Docker daemon (DinD) with smart fallback for LXC / ZFS
echo "[2/4] Starting internal container runtime engine..."

stop_pid() {
    local pid="$1"
    local max_wait="${2:-15}"
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
        kill "$pid" 2>/dev/null || true
        local waited=0
        while kill -0 "$pid" 2>/dev/null && [ "$waited" -lt "$max_wait" ]; do
            sleep 1
            waited=$((waited + 1))
        done
        if kill -0 "$pid" 2>/dev/null; then
            kill -9 "$pid" 2>/dev/null || true
        fi
        wait "$pid" 2>/dev/null || true
    fi
}

DOCKERD_PID=""
start_dockerd() {
    local driver="$1"
    local extra_args="--dns=1.1.1.1 --dns=8.8.8.8"
    if [ -n "$driver" ]; then
        extra_args="$extra_args --storage-driver=$driver"
        echo "      Starting container daemon with --storage-driver=$driver..."
    else
        echo "      Starting container daemon (auto-detect driver)..."
    fi
    dockerd-entrypoint.sh dockerd $extra_args > /var/log/dockerd.log 2>&1 &
    DOCKERD_PID=$!
}

# Start dockerd initially
start_dockerd ""

echo "      Waiting for container daemon readiness..."
retries=0
max_retries=90
attempted_fuse_overlayfs=false
attempted_vfs=false
daemon_ready=false

while [ $retries -lt $max_retries ]; do
    if docker info > /dev/null 2>&1; then
        echo "      Container daemon ready in ${retries}s."
        daemon_ready=true
        break
    fi

    # Check if dockerd process exited unexpectedly or hung past max_retries
    if [ -n "$DOCKERD_PID" ] && ! kill -0 $DOCKERD_PID 2>/dev/null; then
        echo "[!] Container daemon process exited. Last 15 log lines:"
        tail -n 15 /var/log/dockerd.log 2>/dev/null || true
    elif [ $((retries + 1)) -lt $max_retries ]; then
        sleep 1
        retries=$((retries + 1))
        continue
    else
        echo "[!] Container daemon timed out after ${max_retries}s. Stopping hung daemon and trying fallback..."
        tail -n 15 /var/log/dockerd.log 2>/dev/null || true
        stop_pid "$DOCKERD_PID" 10
        DOCKERD_PID=""
    fi

    # Fallback order: auto -> fuse-overlayfs (avoids vfs ZFS copy-up) -> vfs
    if [ "$attempted_fuse_overlayfs" != "true" ] && command -v fuse-overlayfs >/dev/null 2>&1; then
        echo "[i] Retrying container engine with fallback fuse-overlayfs storage driver..."
        attempted_fuse_overlayfs=true
        start_dockerd "fuse-overlayfs"
        retries=0
        sleep 2
        continue
    fi
    if [ "$attempted_vfs" != "true" ]; then
        echo "[i] Retrying container engine with fallback vfs storage driver..."
        attempted_vfs=true
        start_dockerd "vfs"
        retries=0
        sleep 2
        continue
    fi
    echo "[ERROR] Container daemon failed to start with available storage drivers."
    break
done

# 5. Handle stack startup if daemon is ready
stop_temp_portal() {
    if [ -n "$PORTAL_PID" ]; then
        kill "$PORTAL_PID" 2>/dev/null || true
        local waited=0
        while kill -0 "$PORTAL_PID" 2>/dev/null && [ $waited -lt 10 ]; do
            sleep 1
            waited=$((waited + 1))
        done
        if kill -0 "$PORTAL_PID" 2>/dev/null; then
            kill -9 "$PORTAL_PID" 2>/dev/null || true
        fi
        wait "$PORTAL_PID" 2>/dev/null || true
        PORTAL_PID=""
    fi
}

ensure_fallback_portal() {
    if ! curl -fsS http://127.0.0.1:8088/healthz >/dev/null 2>&1; then
        python3 -u /app/docker/all-in-one/portal_server.py > /var/log/portal_server.log 2>&1 &
        PORTAL_PID=$!
    fi
}

if [ "$daemon_ready" = "true" ]; then
    cd /app
    mkdir -p /runtime
    rm -f /runtime/appliance-startup-failed

    # The controller starts BttrSubs separately so an optional subtitle service
    # cannot prevent the network-connected portal from becoming available.
    # Filter out optional services scaled to 0 replicas so DinD boot does not
    # build, pull, or start disabled services (e.g., anime-kitsu, jikan-*, cloudflared).
    compose_json=$(docker compose config --format json)
    enabled_services=$(printf '%s' "$compose_json" | python3 -c "import json, sys; cfg=json.load(sys.stdin); print('\n'.join(k for k, v in cfg.get('services', {}).items() if v.get('deploy', {}).get('replicas') != 0))")
    mapfile -t build_services < <(printf '%s' "$compose_json" | python3 -c "import json, sys; cfg=json.load(sys.stdin); print('\n'.join(k for k, v in cfg.get('services', {}).items() if 'build' in v and v.get('deploy', {}).get('replicas') != 0))" | sed -e '/^$/d')
    mapfile -t startup_services < <(printf '%s\n' "$enabled_services" | sed -e '/^bttrsubs$/d' -e '/^stack-bootstrap$/d' -e '/^$/d')

    # Build the patched services before starting them; do not silently use an
    # upstream image in place of a service with a local build definition.
    build_ok=true
    if [ ${#build_services[@]} -gt 0 ]; then
        if ! docker compose build "${build_services[@]}"; then
            echo "[!] Compose image build failed; retrying once..."
            sleep 5
            if ! docker compose build "${build_services[@]}"; then
                echo "[ERROR] Compose image build failed."
                build_ok=false
            fi
        fi
    fi

    if [ "$build_ok" = "true" ]; then
        echo "[3/4] Starting controller and network-connected setup portal..."
        if ! docker compose up -d --no-build --wait --wait-timeout 180 controller; then
            echo "[!] Controller startup failed; inspecting logs and retrying once..."
            docker compose logs --tail 30 controller 2>&1 || true
            docker compose up -d --no-build --force-recreate --wait --wait-timeout 180 controller || true
        fi

        # Stop only the temporary host-side portal before binding the real portal.
        # Never launch setup_stack.py on this host: Compose DNS is container-local.
        stop_temp_portal

        # Start the networked portal before pulling/booting the heavier media stack
        # so its package setup and healthcheck do not contend with bulk image I/O.
        if ! docker compose up -d --no-deps --no-build --wait --wait-timeout 180 portal; then
            echo "[!] Portal startup failed; inspecting portal logs and retrying once..."
            docker compose ps -a portal 2>&1 || true
            docker compose logs --tail 40 portal 2>&1 || true
            if ! docker compose up -d --no-deps --no-build --force-recreate --wait --wait-timeout 180 portal; then
                echo "[ERROR] Network-connected portal failed to become healthy."
                docker compose ps -a portal 2>&1 || true
                docker compose logs --tail 40 portal 2>&1 || true
            fi
        fi

        echo "[4/4] Pulling and starting remaining stack services..."
        if ! python3 /app/docker/all-in-one/pull_images.py "${startup_services[@]}"; then
            echo 'Image download failed; check registry/network errors in appliance logs and restart to retry.' > /runtime/appliance-startup-failed
            echo "[ERROR] Image download failed. Portal remains available; stack services have not started."
        elif docker compose up -d --remove-orphans --no-build --pull never --wait --wait-timeout 600 "${startup_services[@]}"; then
            # Use the same controller action as the setup button. It applies the
            # saved environment and runs bootstrap inside the service network.
            if ! docker compose exec -T portal python3 -c 'import importlib.util; s=importlib.util.spec_from_file_location("portal", "/app/docker/all-in-one/portal_server.py"); p=importlib.util.module_from_spec(s); s.loader.exec_module(p); p.launch_setup()'; then
                echo "[!] Automatic setup could not start. Open the portal and choose Connect my stack."
            fi
        else
            echo "Service startup failed; inspect inner Compose status and logs." > /runtime/appliance-startup-failed
            echo "[ERROR] Service startup failed. Inspect inner Compose status and logs."
            docker compose ps -a 2>&1 || true
            docker compose logs --tail 30 2>&1 || true
            # Keep a reachable status page if the real portal could not start.
            ensure_fallback_portal
        fi
    else
        ensure_fallback_portal
    fi

    echo ""
    echo "=================================================================="
    echo " Appliance started. Check portal readiness and setup progress. "
    echo "=================================================================="
    echo " • Appliance Web Portal:   http://localhost:8088"
    echo " • AIOStreams Portal:     http://localhost:3001"
    echo " • AIOMetadata:           http://localhost:4005"
    echo " • Pictorium:             http://localhost:8090"
    echo " • BttrSubs Subtitles:    http://localhost:7000"
    echo " • Yomi Anime Meta:       http://localhost:7006"
    echo " • Prowlarr Indexers:     http://localhost:9696"
    echo " • Zilean Hash Cache:     http://localhost:8181"
    echo "=================================================================="
    echo ""

    cleanup() {
        echo ""
        echo "[!] Stopping all stack services cleanly..."
        docker compose --profile test down -t 60 || true
        stop_pid "$PORTAL_PID" 10
        PORTAL_PID=""
        stop_pid "$DOCKERD_PID" 20
        DOCKERD_PID=""
        echo "[✓] All services halted."
        exit 0
    }
    trap cleanup SIGTERM SIGINT

    # Stream aggregator logs to container stdout
    # Keep the supervisor alive even if an application exits or logs disconnect.
    while true; do sleep 5 & wait $!; done
else
    echo "=================================================================="
    echo " [!] Internal container engine is still initializing or needs     "
    echo "     privileges. Web Portal remains active on port 8088.          "
    echo "=================================================================="

    cleanup_idle() {
        echo ""
        echo "[!] Shutting down appliance..."
        stop_pid "$PORTAL_PID" 10
        PORTAL_PID=""
        stop_pid "$DOCKERD_PID" 20
        DOCKERD_PID=""
        exit 0
    }
    trap cleanup_idle SIGTERM SIGINT

    # Keep container alive so web portal on port 8088 stays online and accessible
    tail -f /var/log/portal_server.log /var/log/dockerd.log
fi
