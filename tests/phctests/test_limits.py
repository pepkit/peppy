import json
import os
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
import requests

from peppy.pephubclient.connection import resolve_connection
from peppy.pephubclient.constants import DEFAULT_BASE_URL, CachedToken
from peppy.pephubclient.exceptions import RateLimitError, ResponseError
from peppy.pephubclient.files_manager import FilesManager
from peppy.pephubclient.helpers import RequestManager
from peppy.pephubclient.pacing import Pacer
from peppy.pephubclient.pephub_oauth.models import PEPHubDeviceTokenResponse
from peppy.pephubclient.pephub_oauth.pephub_oauth import PEPHubAuth, SignIn
from peppy.pephubclient.pephubclient import PEPHubClient

BASE = "https://pephub.test/"
RATE_LIMITED = {"detail": {"error": "rate_limited", "message": "Too many requests."}}


def make_response(status: int, body=None, headers: dict | None = None):
    response = requests.Response()
    response.status_code = status
    if isinstance(body, str):
        response._content = body.encode()
    else:
        response._content = json.dumps(body).encode() if body is not None else b""
    response.headers.update(headers or {})
    return response


class FakeTransport:
    """Stands in for requests.request: answers from a queue, records each call."""

    def __init__(self):
        self.answers = []
        self.calls = []

    def __call__(self, method, url, headers=None, json=None, **kwargs):
        self.calls.append(
            {"method": method, "url": url, "headers": headers, "json": json}
        )
        return self.answers.pop(0)


@pytest.fixture(autouse=True)
def no_base_url_env(monkeypatch):
    monkeypatch.delenv("PEPHUB_BASE_URL", raising=False)


@pytest.fixture
def transport(monkeypatch):
    fake = FakeTransport()
    monkeypatch.setattr("peppy.pephubclient.helpers.requests.request", fake)
    return fake


@pytest.fixture
def sleeps(monkeypatch):
    waits = []
    monkeypatch.setattr("peppy.pephubclient.helpers.time.sleep", waits.append)
    return waits


@pytest.mark.parametrize(
    "stored, auth",
    [
        (CachedToken(token="abc", base_url=BASE), "Bearer abc"),
        (CachedToken(base_url=BASE), None),
        (None, None),
    ],
)
def test_resolve_connection(stored, auth, monkeypatch):
    connection = resolve_connection(stored)
    assert connection.headers.get("Authorization") == auth
    assert connection.base_url == (BASE if stored else DEFAULT_BASE_URL)

    monkeypatch.setenv("PEPHUB_BASE_URL", "https://other.test")
    assert resolve_connection(stored).base_url == "https://other.test/"


@pytest.mark.parametrize(
    "answer, wait",
    [
        (make_response(429, RATE_LIMITED, {"Retry-After": "5"}), 5),
        # nginx's own 429: an HTML page and no Retry-After.
        (make_response(429, "<html>429 Too Many Requests</html>"), 1),
    ],
)
def test_short_rate_limit_is_retried(answer, wait, transport, sleeps):
    transport.answers = [answer, make_response(200, {})]

    response = RequestManager().send_request("GET", f"{BASE}api/v1/projects/a/b")

    assert response.status_code == 200
    assert sleeps == [wait]
    assert len(transport.calls) == 2


@pytest.mark.parametrize(
    "retry_after, calls",
    [
        ("3600", 1),  # too long to wait
        ("5", 4),  # short, but every retry is refused too
    ],
)
def test_rate_limit_raises(retry_after, calls, transport, sleeps):
    transport.answers = [
        make_response(429, RATE_LIMITED, {"Retry-After": retry_after})
        for _ in range(calls)
    ]

    with pytest.raises(RateLimitError) as err:
        RequestManager().send_request("GET", f"{BASE}api/v1/projects/a/b")

    assert err.value.retry_after == int(retry_after)
    assert len(transport.calls) == calls
    assert len(sleeps) == calls - 1


def test_refused_token_is_refreshed_once(token_file, transport, sleeps):
    FilesManager.save_token_data(
        token_file, CachedToken(token="old", refresh_token="r1", base_url=BASE)
    )
    client = PEPHubClient()
    transport.answers = [
        make_response(401, {"detail": {"error": "invalid_token", "message": "x"}}),
        make_response(200, {"jwt_token": "new", "refresh_token": "r2"}),
        make_response(200, {"sample_name": "s1"}),
    ]

    assert client.sample.get("ns", "prj", "default", "s1") == {"sample_name": "s1"}

    first, refresh, retry = transport.calls
    assert first["headers"]["Authorization"] == "Bearer old"
    assert refresh["url"] == f"{BASE}auth/token/refresh"
    assert refresh["json"] == {"refresh_token": "r1"}
    assert "Authorization" not in refresh["headers"]
    assert retry["headers"]["Authorization"] == "Bearer new"
    # The other sub-clients send the new token too.
    assert client.view.connection.headers["Authorization"] == "Bearer new"


def test_refresh_stores_new_pair_atomically(token_file, transport, monkeypatch):
    FilesManager.save_token_data(
        token_file, CachedToken(token="old", refresh_token="r1", base_url=BASE)
    )
    sign_in = SignIn(token_file)
    transport.answers = [
        make_response(200, {"jwt_token": "new", "refresh_token": "r2"})
    ]

    assert sign_in.refresh()
    assert sorted(os.listdir(os.path.dirname(token_file))) == [
        "jwt.toml",
        "jwt.toml.lock",
    ]

    stored = FilesManager.load_token_data(token_file)
    assert (stored.token, stored.refresh_token, stored.base_url) == ("new", "r2", BASE)

    # A crash while writing leaves the stored pair whole.
    def crash(*args, **kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr("peppy.pephubclient.files_manager.toml.dump", crash)
    with pytest.raises(RuntimeError):
        FilesManager.save_token_data(token_file, CachedToken(token="other"))

    stored = FilesManager.load_token_data(token_file)
    assert (stored.token, stored.refresh_token) == ("new", "r2")
    assert not [f for f in os.listdir(os.path.dirname(token_file)) if "tmp" in f]


def test_clients_refreshing_together_use_a_refresh_token_once(token_file, monkeypatch):
    """PEPhub revokes the whole sign-in when a refresh token is used twice."""
    FilesManager.save_token_data(
        token_file, CachedToken(token="old", refresh_token="r1", base_url=BASE)
    )
    used = []

    def refresh(self, base_url, refresh_token):
        used.append(refresh_token)
        time.sleep(0.05)
        return PEPHubDeviceTokenResponse(jwt_token="new", refresh_token="r2")

    monkeypatch.setattr(PEPHubAuth, "refresh", refresh)
    sign_ins = [SignIn(token_file) for _ in range(8)]
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda s: s.refresh(), sign_ins))

    assert used == ["r1"]
    assert results == [True] * 8
    assert {s.connection.headers["Authorization"] for s in sign_ins} == {"Bearer new"}


def test_token_is_sent_only_to_its_own_server(token_file, monkeypatch):
    FilesManager.save_token_data(token_file, CachedToken(token="abc", base_url=BASE))
    monkeypatch.setenv("PEPHUB_BASE_URL", BASE.rstrip("/"))
    assert SignIn(token_file).signed_in

    monkeypatch.setenv("PEPHUB_BASE_URL", "https://other.test")
    other = SignIn(token_file)
    assert not other.signed_in
    assert "Authorization" not in other.connection.headers


@pytest.mark.parametrize("content", ["not toml = = [", "token = 5", "\x00"])
def test_damaged_sign_in_file_means_signed_out(content, token_file):
    with open(token_file, "w") as f:
        f.write(content)
    assert FilesManager.load_token_data(token_file) == CachedToken()


def test_names_are_url_encoded(transport, sleeps):
    transport.answers = [make_response(200, {}), make_response(404, {})]
    client = PEPHubClient()
    client.sample.get("ns", "a#b", "default", "s/1 ?x")
    assert "/projects/ns/a%23b/samples/s%2F1%20%3Fx?" in transport.calls[0]["url"]

    with pytest.raises(ResponseError):
        client.find_project("n#s")
    assert "/namespaces/n%23s/projects?" in transport.calls[1]["url"]


def test_login_stops_when_the_code_expires(transport, monkeypatch):
    monkeypatch.setattr(
        "peppy.pephubclient.pephub_oauth.pephub_oauth.time.sleep", lambda s: None
    )
    transport.answers = [
        make_response(200, {"device_code": "c", "auth_url": "u"}),
        make_response(401, {}),
        make_response(400, {}),
    ]
    assert PEPHubAuth().login_to_pephub(BASE) is None


def test_pacer_never_exceeds_the_limit_in_any_minute(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr("peppy.pephubclient.pacing.time.monotonic", lambda: now[0])
    monkeypatch.setattr(
        "peppy.pephubclient.pacing.time.sleep", lambda s: now.__setitem__(0, now[0] + s)
    )
    pacer = Pacer()
    sent = []
    for _ in range(23):
        pacer.wait(5)
        sent.append(now[0])
        now[0] += 1

    assert sent[:5] == [1000, 1001, 1002, 1003, 1004]  # no wait at first
    assert all(b - a >= 60 for a, b in zip(sent, sent[5:]))


def test_every_client_shares_one_pace(transport, sleeps, monkeypatch):
    monkeypatch.setattr("peppy.pephubclient.helpers.ANONYMOUS_PER_MINUTE", 3)
    transport.answers = [make_response(200, {}) for _ in range(4)]
    for _ in range(4):
        PEPHubClient().send_request("GET", f"{BASE}api/v1/projects/a/b")
    assert len(sleeps) == 1
