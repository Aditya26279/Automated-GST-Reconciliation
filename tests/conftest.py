import os
from collections import OrderedDict
from tempfile import TemporaryDirectory

import pytest

test_data = TemporaryDirectory(prefix="gst-recon-tests-")
os.environ["GST_DATA_DIR"] = test_data.name
os.environ["GST_WATCH_DIR"] = os.path.join(test_data.name, "automation")

from fastapi.testclient import TestClient
from backend import auth
from backend.main import app


@pytest.fixture(autouse=True)
def isolated_auth_rate_limits(monkeypatch):
    monkeypatch.setattr(auth, "attempts", {action: OrderedDict() for action in auth.RATE_LIMITS})


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as session:
        yield session
