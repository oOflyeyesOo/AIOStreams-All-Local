"""Verify the hardcoded service lists agree with the shared inventory.

`init.service_inventory` is the canonical inventory. Several other files
keep their own copy of (part of) that list — controller restart allow-list,
resource monitor container set, watchdog probe candidates, reachability
specs, and trace-proxy targets. When a service is added or removed, all of
them must move together, or the portal will restart a service the watchdog
never checks (or vice versa).

This check is read-only: it imports the lists and compares names, it does
not start services or contact them.

Known gaps (documented, not yet fixed — see the cleanup audit):
  * trace-proxy does not cover aiostreams or flaresolverr (intentional:
    aiostreams is the tracing caller, flaresolverr exclusion undocumented)
The watchdog gap is closed: tools/watchdog.py now derives its probe
candidates from init.service_inventory.HEALTH_PROBES, so all inventoried
services are covered by construction (in host mode, services with
host_exposed=False in HEALTH_PROBES are legitimately absent — the check
derives that expectation from the same table). Fixing a remaining gap
means adding the service to that list *and* removing it from the KNOWN_*
set below, so this check keeps failing on new drift instead of silently
accepting the old gap forever.
"""

import ast
import os
from pathlib import Path
import sys

# Watchdog filters optional services by replica flag; enable anime so the
# result is deterministic regardless of the caller's environment.
os.environ["AIO_ANIME_REPLICAS"] = "1"

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from init.service_inventory import (
    HEALTH_PROBES,
    INTEGRATIONS,
    SERVICE_CONTAINERS,
    SERVICE_PORT_MAP,
)
from tools.reachability import SERVICE_REACHABILITY_SPECS
from tools.resources import AIO_CONTAINERS
from tools.trace_proxy import TARGETS
from tools.watchdog import get_service_endpoints, is_running_in_docker

KNOWN_TRACE_PROXY_GAPS = {"aiostreams", "flaresolverr"}


def _restart_services():
    """Read RESTART_SERVICES from the controller without importing it.

    Importing docker/controller/controller.py needs its image layout
    (/tools, /init on sys.path); parsing the literal set is enough here
    and keeps this check runnable from a plain checkout.
    """
    root = Path(__file__).resolve().parent.parent
    tree = ast.parse((root / "docker" / "controller" / "controller.py").read_text())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "RESTART_SERVICES" for t in node.targets
        ):
            value = ast.literal_eval(node.value)
            if isinstance(value, set):
                return value
    raise RuntimeError("RESTART_SERVICES not found in docker/controller/controller.py")


def main():
    failures = []
    inventory_hosts = {host for _, host, _, _ in INTEGRATIONS}

    restart_services = _restart_services()
    # Logical hosts restart via their real Compose service (anime-meta -> jikan-api).
    missing = sorted({SERVICE_CONTAINERS.get(host, host) for host in inventory_hosts} - restart_services)
    if missing:
        failures.append(
            "RESTART_SERVICES is missing inventoried services: " + ", ".join(missing)
        )

    missing = sorted(inventory_hosts - set(SERVICE_REACHABILITY_SPECS))
    if missing:
        failures.append(
            "SERVICE_REACHABILITY_SPECS is missing inventoried services: "
            + ", ".join(missing)
        )

    missing = sorted(
        host
        for host in inventory_hosts
        if SERVICE_CONTAINERS.get(host, host) not in AIO_CONTAINERS
    )
    if missing:
        failures.append(
            "AIO_CONTAINERS is missing inventoried services: " + ", ".join(missing)
        )

    missing = sorted(inventory_hosts - set(SERVICE_PORT_MAP))
    if missing:
        failures.append(
            "SERVICE_PORT_MAP is missing inventoried services: " + ", ".join(missing)
        )

    watchdog_services = {c["service"] for c in get_service_endpoints()}
    watchdog_missing = inventory_hosts - watchdog_services
    # In host mode the watchdog can only probe host-exposed services, so a
    # service with host_exposed=False in HEALTH_PROBES is legitimately
    # absent; in Docker it must probe everything in the inventory.
    expected_watchdog_missing = (
        set()
        if is_running_in_docker()
        else {
            host
            for host in inventory_hosts
            if not HEALTH_PROBES.get(host, {}).get("host_exposed", True)
        }
    )
    if watchdog_missing != expected_watchdog_missing:
        failures.append(
            "Watchdog probe coverage changed: missing "
            + ", ".join(sorted(watchdog_missing))
            + " (expected missing: "
            + ", ".join(sorted(expected_watchdog_missing))
            + "). Update the watchdog candidates and HEALTH_PROBES together."
        )

    trace_missing = inventory_hosts - set(TARGETS)
    if trace_missing != KNOWN_TRACE_PROXY_GAPS:
        failures.append(
            "Trace-proxy coverage changed: missing "
            + ", ".join(sorted(trace_missing))
            + " (known gaps: "
            + ", ".join(sorted(KNOWN_TRACE_PROXY_GAPS))
            + "). Update TARGETS and KNOWN_TRACE_PROXY_GAPS together."
        )

    if failures:
        for failure in failures:
            print(failure, file=sys.stderr)
        return 1

    print(
        f"Verified {len(inventory_hosts)} inventoried services across "
        "restart, reachability, resources, port-map, watchdog "
        f"(missing: {len(expected_watchdog_missing)}), and trace-proxy "
        f"(known gaps: {len(KNOWN_TRACE_PROXY_GAPS)})."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
