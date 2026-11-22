import asyncio
import json

from app import core_registry


def test_optional_registry_heartbeat_is_disabled_without_credentials(monkeypatch):
    monkeypatch.setattr(core_registry, "CORE_URL", "")
    monkeypatch.setattr(core_registry, "SERVICE_TOKEN", "")
    asyncio.run(core_registry.heartbeat())


def test_registry_publisher_checks_readiness_and_sends_owner_token(monkeypatch):
    requests = []

    class Response:
        status = 200
        def __enter__(self):
            return self
        def __exit__(self, *_args):
            return None

    def fake_urlopen(request, timeout):
        requests.append((request, timeout))
        return Response()

    monkeypatch.setattr(core_registry, "CORE_URL", "http://orion-core:8000")
    monkeypatch.setattr(core_registry, "SERVICE_TOKEN", "f" * 40)
    monkeypatch.setattr(core_registry.urllib.request, "urlopen", fake_urlopen)
    core_registry._publish()

    health_url = requests[0][0]
    assert (health_url.full_url if hasattr(health_url, "full_url") else health_url).endswith("/health/ready")
    registration = requests[1][0]
    assert registration.full_url.endswith("/registry/services/forge")
    assert registration.get_header("Authorization") == "Bearer " + "f" * 40
    assert json.loads(registration.data)["health"] == "healthy"
