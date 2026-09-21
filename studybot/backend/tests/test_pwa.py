"""The installable-app files: manifest, icons and service worker."""
import json
import re
import struct

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.rag.pipeline import StudyBot


@pytest.fixture
def client(settings, embedder):
    with TestClient(create_app(settings, StudyBot(settings, embedder=embedder))) as anonymous:
        yield anonymous  # deliberately not signed in: these files must be public


def png_size(data: bytes) -> tuple[int, int]:
    assert data[:8] == b"\x89PNG\r\n\x1a\n", "not a PNG"
    return struct.unpack(">II", data[16:24])


def test_manifest_meets_the_install_requirements(client):
    response = client.get("/manifest.webmanifest")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/manifest+json")
    assert response.headers["cache-control"] == "no-cache"
    manifest = response.json()
    assert manifest["name"] == "StudyBot" and manifest["start_url"] == "/" and manifest["scope"] == "/"
    assert manifest["display"] == "standalone"
    assert re.fullmatch(r"#[0-9a-fA-F]{6}", manifest["theme_color"]) and re.fullmatch(r"#[0-9a-fA-F]{6}", manifest["background_color"])
    sizes = {(i["sizes"], i["purpose"]) for i in manifest["icons"]}
    assert ("192x192", "any") in sizes and ("512x512", "any") in sizes and ("512x512", "maskable") in sizes


def test_every_manifest_icon_exists_and_has_the_size_it_claims(client):
    for icon in client.get("/manifest.webmanifest").json()["icons"]:
        image = client.get(icon["src"])
        assert image.status_code == 200 and image.headers["content-type"] == icon["type"] == "image/png", icon["src"]
        width, height = png_size(image.content)
        assert f"{width}x{height}" == icon["sizes"], icon["src"]
    assert png_size(client.get("/static/icons/apple-touch-icon.png").content) == (180, 180)


def test_the_page_links_the_manifest_and_icons(client):
    html = client.get("/").text
    assert 'rel="manifest" href="/manifest.webmanifest"' in html
    assert 'rel="apple-touch-icon"' in html and 'name="theme-color"' in html
    assert 'name="viewport"' in html


def test_service_worker_is_served_from_the_root_and_never_cached(client):
    response = client.get("/sw.js")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/javascript")
    assert response.headers["cache-control"] == "no-cache", "a cached worker would block updates"
    assert "content-security-policy" in response.headers


def test_service_worker_never_touches_the_api_or_writes(client):
    worker = client.get("/sw.js").text
    assert "url.pathname.startsWith('/api/')" in worker and "request.method !== 'GET'" in worker
    assert "url.origin !== self.location.origin" in worker
    assert "cache.put" in worker and "/api" not in worker.split("cache.put")[1].split("\n")[0]


def test_every_file_the_worker_precaches_actually_exists(client):
    """A single 404 in cache.addAll() makes the whole worker fail to install."""
    worker = client.get("/sw.js").text
    shell = re.search(r"const SHELL = \[(.*?)\];", worker, re.S).group(1)
    urls = re.findall(r"'([^']+)'", shell)
    assert len(urls) >= 5
    for url in urls:
        assert client.get(url).status_code == 200, f"{url} is in the worker's precache list but is missing"


def test_the_manifest_is_valid_json_with_no_trailing_junk():
    from pathlib import Path
    text = (Path(__file__).parents[1] / "app" / "static" / "manifest.webmanifest").read_text(encoding="utf-8")
    assert json.loads(text)["short_name"] == "StudyBot"
