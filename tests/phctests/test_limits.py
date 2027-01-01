import itertools
import json
import os
import stat
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
import requests

from peppy.pephubclient.connection import resolve_connection
from peppy.pephubclient.constants import DEFAULT_BASE_URL, CachedToken
from peppy.pephubclient.exceptions import (
    RateLimitError,
    ResponseError,
    SignInNotWritableError,
)
from peppy.pephubclient.files_manager import FilesManager
from peppy.pephubclient.helpers import MAX_ADOPTIONS, RequestManager
from peppy.pephubclient.pacing import Pacer
from peppy.pephubclient.pephub_oauth.models import PEPHubDeviceTokenResponse
from peppy.pephubclient.pephub_oauth.pephub_oauth import PEPHubAuth, SignIn
from peppy.pephubclient.pephubclient import PEPHubClient

BASE = "https://pephub.test/"
RATE_LIMITED = {"detail": {"error": "rate_limited", "message": "Too many requests."}}
REFUSED_TOKEN = {"detail": {"error": "invalid_token", "message": "JWT has expired"}}

# Root ignores permission bits, and they do not make a folder read-only on Windows.
needs_read_only_folders = pytest.mark.skipif(
    os.name == "nt" or os.geteuid() == 0,
    reason="A read-only folder cannot be made here",
)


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
        make_response(401, REFUSED_TOKEN),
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


def test_a_stale_adopted_token_is_refreshed(token_file, transport):
    """
    Another process stored a newer pair, but that pair is stale too. Adopting
    it must not use up the one refresh the call is allowed.
    """
    FilesManager.save_token_data(
        token_file, CachedToken(token="old", refresh_token="r1", base_url=BASE)
    )
    sign_in = SignIn(token_file)  # holds "old"
    FilesManager.save_token_data(
        token_file, CachedToken(token="other", refresh_token="r2", base_url=BASE)
    )
    transport.answers = [
        make_response(401, REFUSED_TOKEN),
        make_response(401, REFUSED_TOKEN),
        make_response(200, {"jwt_token": "new", "refresh_token": "r3"}),
        make_response(200, {"sample_name": "s1"}),
    ]

    response = RequestManager(sign_in).send_request("GET", f"{BASE}api/v1/projects/a/b")

    assert response.status_code == 200
    assert [c["headers"].get("Authorization") for c in transport.calls] == [
        "Bearer old",
        "Bearer other",  # adopted from disk
        None,  # the refresh itself sends no token
        "Bearer new",
    ]
    # The adopted pair's refresh token is the one spent, not the refused one.
    assert transport.calls[2]["json"] == {"refresh_token": "r2"}


def test_adopting_stops_after_a_few_tries(token_file, transport, monkeypatch):
    """A process that keeps storing stale tokens must not loop forever."""
    FilesManager.save_token_data(
        token_file, CachedToken(token="t0", refresh_token="r0", base_url=BASE)
    )
    sign_in = SignIn(token_file)
    counter = itertools.count(1)
    monkeypatch.setattr(
        FilesManager,
        "load_token_data",
        staticmethod(
            lambda path: CachedToken(
                token=f"t{next(counter)}", refresh_token="r", base_url=BASE
            )
        ),
    )
    transport.answers = [make_response(401, REFUSED_TOKEN) for _ in range(5)]

    with pytest.raises(ResponseError):
        RequestManager(sign_in).send_request("GET", f"{BASE}api/v1/projects/a/b")

    assert len(transport.calls) == 1 + MAX_ADOPTIONS


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_a_refused_refresh_asks_for_a_new_sign_in(status, token_file, transport):
    """
    A refresh token stops working when PEPhub restarts, and the whole chain
    ends 60 days after sign-in. Neither may surface as a bare status code.
    """
    FilesManager.save_token_data(
        token_file, CachedToken(token="old", refresh_token="r1", base_url=BASE)
    )
    transport.answers = [
        make_response(401, REFUSED_TOKEN),
        make_response(status, {"detail": "Invalid refresh token"}),
    ]

    with pytest.raises(ResponseError) as err:
        RequestManager(SignIn(token_file)).send_request(
            "GET", f"{BASE}api/v1/projects/a/b"
        )

    assert "peppy phc login" in str(err.value)
    assert str(status) not in str(err.value)


@pytest.fixture
def read_only_folder(tmp_path):
    """A folder that can be read and not written. Writable again for cleanup."""
    folder = tmp_path / "ro"
    folder.mkdir()
    yield folder
    folder.chmod(stat.S_IRWXU)


@needs_read_only_folders
def test_a_sign_in_is_read_from_a_read_only_folder(read_only_folder):
    """A read-only home or a shared install still signs its calls."""
    path = str(read_only_folder / "jwt.toml")
    FilesManager.save_token_data(
        path, CachedToken(token="abc", refresh_token="r1", base_url=BASE)
    )
    read_only_folder.chmod(stat.S_IRUSR | stat.S_IXUSR)

    sign_in = SignIn(path)

    assert sign_in.connection.headers["Authorization"] == "Bearer abc"
    # Reading waits for no lock the folder will never hold.
    with FilesManager.lock(path):
        assert FilesManager.load_token_data(path).token == "abc"


@needs_read_only_folders
@pytest.mark.parametrize("subfolder", ["", "nope"])
def test_saving_a_sign_in_names_the_folder_it_cannot_write(
    subfolder, read_only_folder, transport
):
    """Only saving fails, and it says which folder and what to do about it."""
    folder = read_only_folder / subfolder if subfolder else read_only_folder
    path = str(folder / "jwt.toml")
    read_only_folder.chmod(stat.S_IRUSR | stat.S_IXUSR)

    with pytest.raises(SignInNotWritableError) as err:
        FilesManager.save_token_data(path, CachedToken(token="abc"))

    assert str(folder) in str(err.value)
    assert "PH_HOME" in str(err.value)


@needs_read_only_folders
@pytest.mark.parametrize("unwritable", ["folder", "lock file", "folder, not lock"])
def test_the_refresh_token_is_not_spent_if_the_new_pair_cannot_be_kept(
    unwritable, read_only_folder, transport
):
    """
    PEPhub revokes the sign-in when a spent refresh token comes back. So the
    refresh must not be sent when its answer would be lost, or when another
    process could be sending the same one.
    """
    path = str(read_only_folder / "jwt.toml")
    FilesManager.save_token_data(
        path, CachedToken(token="old", refresh_token="r1", base_url=BASE)
    )
    lock_file = read_only_folder / "jwt.toml.lock"
    if unwritable != "folder":
        lock_file.touch()
    if unwritable == "lock file":
        lock_file.chmod(stat.S_IRUSR)
    else:
        read_only_folder.chmod(stat.S_IRUSR | stat.S_IXUSR)

    with pytest.raises(SignInNotWritableError) as err:
        SignIn(path).renew()

    assert transport.calls == []
    assert str(read_only_folder) in str(err.value)
    assert isinstance(err.value, OSError)


def test_a_new_pair_that_could_not_be_saved_is_still_used(
    token_file, transport, monkeypatch
):
    """On a full disk, the old refresh token must not be sent a second time."""
    FilesManager.save_token_data(
        token_file, CachedToken(token="old", refresh_token="r1", base_url=BASE)
    )
    sign_in = SignIn(token_file)
    transport.answers = [
        make_response(200, {"jwt_token": "new", "refresh_token": "r2"}),
        make_response(200, {"jwt_token": "newer", "refresh_token": "r3"}),
    ]

    def disk_full(path, token):
        raise OSError("No space left on device")

    with monkeypatch.context() as m:
        m.setattr(FilesManager, "save_token_data", staticmethod(disk_full))
        with pytest.raises(OSError):
            sign_in.renew()
    assert sign_in.connection.headers["Authorization"] == "Bearer new"

    sign_in.renew()  # "new" has expired, and the disk still holds r1

    assert [c["json"]["refresh_token"] for c in transport.calls] == ["r1", "r2"]
    assert FilesManager.load_token_data(token_file).refresh_token == "r3"


def test_a_sign_in_to_another_server_is_not_adopted(token_file, transport):
    """The call goes back to the same server, which must not get that token."""
    FilesManager.save_token_data(
        token_file, CachedToken(token="old", refresh_token="r1", base_url=BASE)
    )
    sign_in = SignIn(token_file)
    FilesManager.save_token_data(
        token_file,
        CachedToken(token="secret", refresh_token="r2", base_url="https://b.test/"),
    )
    transport.answers = [make_response(401, REFUSED_TOKEN)]

    with pytest.raises(ResponseError):
        RequestManager(sign_in).send_request("GET", f"{BASE}api/v1/projects/a/b")

    assert [c["headers"]["Authorization"] for c in transport.calls] == ["Bearer old"]
