import pytest
from typer.testing import CliRunner

from peppy.cli import app
from peppy.eido import cli


@pytest.fixture
def calls(monkeypatch):
    """What the commands pass on, without reading a project."""
    seen = {}
    monkeypatch.setattr(
        cli,
        "Project",
        lambda pep, amendments, **kw: seen.update(pep=pep, am=amendments),
    )
    monkeypatch.setattr(
        cli, "convert_project", lambda p, fmt, kwargs: seen.update(kwargs=kwargs)
    )
    monkeypatch.setattr(
        cli, "inspect_project", lambda p, names, limit: seen.update(names=names)
    )
    return seen


def run(*args):
    return CliRunner().invoke(app, ["eido", *args])


@pytest.mark.parametrize(
    "args",
    [
        "p.yaml -a x=1 y=b=2 -p a=1 b=2 --amendments m n",
        "-a x=1 y=b=2 -p a=1 b=2 --amendments m n p.yaml",
        "-a x=1 -a y=b=2 --amendments m --amendments n -p a=1 -p b=2 -- p.yaml",
    ],
)
def test_convert_takes_several_values_per_option(args, calls):
    result = run("convert", *args.split())
    assert result.exit_code == 0, result.output
    assert calls["pep"] == "p.yaml"
    assert list(calls["am"]) == ["m", "n"]
    assert calls["kwargs"] == {"x": "1", "y": "b=2", "paths": {"a": "1", "b": "2"}}


@pytest.mark.parametrize(
    "args, names",
    [
        ("p.yaml -n s1 s2 -l 5", ["s1", "s2"]),
        ("-n s1 s2 -l 5 p.yaml", ["s1", "s2"]),
        ("-l 5 -n s1 p.yaml", ["s1"]),
    ],
)
def test_inspect_takes_several_samples(args, names, calls):
    result = run("inspect", *args.split())
    assert result.exit_code == 0, result.output
    assert calls["pep"] == "p.yaml"
    assert list(calls["names"]) == names


@pytest.mark.parametrize("args", ["validate p.yaml", "validate -s s.yaml", "inspect"])
def test_missing_arguments_are_an_error(args, calls):
    assert run(*args.split()).exit_code == 2
    assert not calls
