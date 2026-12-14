import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("ASSETLENS_LLM", "heuristic")
os.environ.setdefault("ASSETLENS_ONLINE_GEOCODE", "0")
os.environ.setdefault("ASSETLENS_ONLINE_HAZARDS", "0")


@pytest.fixture(autouse=True, scope="session")
def _isolated_cache(tmp_path_factory):
    os.environ["ASSETLENS_GEOCODE_CACHE"] = str(tmp_path_factory.mktemp("cache") / "geocode.sqlite")
    from assetlens import geo

    geo._cache.cache_clear()
    yield


@pytest.fixture(scope="session")
def corpus(tmp_path_factory):
    from assetlens.synth.generate import generate

    out = tmp_path_factory.mktemp("corpus")
    generate(out)
    return out


@pytest.fixture(scope="session")
def extended(tmp_path_factory):
    from assetlens.synth.generate import generate

    out = tmp_path_factory.mktemp("extended")
    generate(out, profile="extended")
    return out


@pytest.fixture
def sqlite_store(tmp_path):
    from assetlens.store import SQLiteStore

    return SQLiteStore(tmp_path / "register.db")


@pytest.fixture(scope="session")
def pg_url():
    url = os.getenv("ASSETLENS_TEST_PG")
    if not url:
        pytest.skip("set ASSETLENS_TEST_PG to a PostGIS database URL to run Postgres tests")
    return url


class FakeResponse:
    def __init__(self, payload=None, content=b"", status=200):
        self._payload = payload
        self.content = content if content else json.dumps(payload).encode() if payload is not None else b""
        self.status_code = status
        self.text = self.content.decode(errors="ignore")

    def json(self):
        return self._payload if self._payload is not None else json.loads(self.content)

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeSession:
    """Routes GET/POST by URL substring to canned responses and records calls."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def _match(self, url):
        for key, resp in self.routes.items():
            if key in url:
                return resp(url) if callable(resp) else resp
        return FakeResponse({}, status=404)

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append(("GET", url, params))
        return self._match(url)

    def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append(("POST", url, json))
        return self._match(url)


@pytest.fixture
def fake_session():
    return FakeSession
