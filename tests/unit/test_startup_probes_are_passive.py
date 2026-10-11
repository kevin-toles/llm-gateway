"""Request-driven lifecycle: startup model discovery is a probe, not a request.

Observed 2026-10-11: with the Option A lifecycle client installed, llm-gateway's
init-time `/v1/models` discovery against a stopped inference-service (:8085) made
the lifecycle daemon cold-start llama-server (~5 GB wired) on every gateway boot.
"""
import socket

import platform_lifecycle

from src.providers.inference import InferenceServiceProvider


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_model_discovery_does_not_start_inference(tmp_path, monkeypatch):
    port = _free_port()  # nothing listening: the target is "stopped"
    manifest = tmp_path / "services.toml"
    manifest.write_text(f'[services.inference-service-cpp]\nport = {port}\nready_path = "/ready"\n')
    ensured, reported = [], []
    monkeypatch.setattr(platform_lifecycle, "_ensure_ready", lambda s, t: ensured.append(s) or True)
    monkeypatch.setattr(platform_lifecycle, "_report_activity", reported.append)
    platform_lifecycle.install(service="llm-gateway", manifest_path=str(manifest), force=True)
    try:
        InferenceServiceProvider(base_url=f"http://127.0.0.1:{port}")
    finally:
        platform_lifecycle.uninstall()
    assert ensured == [] and reported == []
