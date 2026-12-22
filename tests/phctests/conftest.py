import os

import pytest

from peppy.pephubclient.pacing import Pacer
from peppy.pephubclient.pephub_oauth.models import InitializeDeviceCodeResponse


@pytest.fixture(autouse=True)
def token_file(tmp_path, monkeypatch):
    """Keep every test away from the real sign-in in ~/.pephubclient."""
    path = str(tmp_path / "jwt.toml")
    monkeypatch.setattr(
        "peppy.pephubclient.pephub_oauth.pephub_oauth.PATH_TO_TOKEN_FILE", path
    )
    return path


@pytest.fixture(autouse=True)
def fresh_pacer(monkeypatch):
    """Calls made by one test do not slow down the next."""
    monkeypatch.setattr("peppy.pephubclient.helpers.PACER", Pacer())


@pytest.fixture
def SAMPLE_PEP():
    return os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data",
        "phcdata",
        "sample_pep",
        "subsamp_config.yaml",
    )


@pytest.fixture()
def test_raw_pep_return():
    sample_prj = {
        "config": {
            "This": "is config",
            "description": "desc",
            "name": "sample name",
        },
        "subsamples": [],
        "samples": [
            {"time": "0", "file_path": "source1", "sample_name": "pig_0h"},
            {"time": "1", "file_path": "source1", "sample_name": "pig_1h"},
            {"time": "0", "file_path": "source1", "sample_name": "frog_0h"},
        ],
    }
    return sample_prj


@pytest.fixture
def requests_get_mock(mocker):
    return mocker.patch("requests.get")


@pytest.fixture
def input_return_mock(monkeypatch):
    return monkeypatch.setattr("builtins.input", lambda: None)


@pytest.fixture
def test_jwt():
    return (
        "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
        "eyJsb2dpbiI6InJhZmFsc3RlcGllbiIsImlkIjo0MzkyNjUyMiwib3JnYW5pemF0aW9ucyI6bnVsbH0."
        "mgBP-7x5l9cqufhzdVi0OFA78pkYDEymwPFwud02BAc"
    )


@pytest.fixture()
def device_code_return():
    device_code = "asdf2345"
    return InitializeDeviceCodeResponse(
        device_code=device_code,
        auth_url=f"any_base_url/auth/device/login/{device_code}",
    )
