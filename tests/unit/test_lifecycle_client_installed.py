"""Option A (HWC-AUTO-START-IMPLEMENTATION addendum): service-to-service calls go
through the shared `platform-lifecycle-client` so a stopped target is started by
the lifecycle daemon (:8079) and every call counts as activity for its idle clock.
"""
from pathlib import Path

MAIN = Path(__file__).resolve().parents[2] / "src" / "main.py"


def test_main_installs_lifecycle_client_before_building_the_app():
    source = MAIN.read_text()
    call = 'platform_lifecycle.install(service="llm-gateway")'
    assert call in source
    assert source.index(call) < source.index("FastAPI(")


def test_lifecycle_client_is_installed_in_this_environment():
    import platform_lifecycle

    assert callable(platform_lifecycle.install)
