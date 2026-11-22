"""Opt-in, non-blocking registration with ORION Core."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import urllib.error
import urllib.request

logger = logging.getLogger("forge.core_registry")
CORE_URL = os.getenv("ORION_CORE_URL", "").rstrip("/")
SERVICE_TOKEN = os.getenv("ORION_SERVICE_TOKEN", "")


def _publish() -> None:
    try:
        with urllib.request.urlopen("http://127.0.0.1:8000/health/ready", timeout=2) as probe:
            health = "healthy" if probe.status == 200 else "unhealthy"
    except (OSError, urllib.error.URLError):
        health = "unhealthy"
    request = urllib.request.Request(
        f"{CORE_URL}/api/v1/registry/services/forge",
        data=json.dumps({"base_url": "http://forge-api:8000", "health": health, "ttl_seconds": 120, "metadata": {"api": "v1"}}).encode(),
        headers={"Authorization": f"Bearer {SERVICE_TOKEN}", "Content-Type": "application/json"},
        method="PUT",
    )
    with urllib.request.urlopen(request, timeout=3) as response:
        if response.status != 200:
            raise RuntimeError(f"Core returned HTTP {response.status}")


async def heartbeat() -> None:
    if not CORE_URL or len(SERVICE_TOKEN) < 32:
        return
    while True:
        try:
            await asyncio.to_thread(_publish)
        except (OSError, ValueError, urllib.error.URLError, RuntimeError) as exc:
            logger.warning("Core registry heartbeat unavailable: %s", type(exc).__name__)
        await asyncio.sleep(40)


def stop_heartbeat(task: asyncio.Task) -> None:
    task.cancel()
