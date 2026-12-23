import re

from typer.testing import CliRunner

from peppy.cli import app


def options(*args: str) -> set[str]:
    """The long options a command's help lists."""
    result = CliRunner().invoke(app, [*args, "--help"])
    assert result.exit_code == 0, result.output
    return set(re.findall(r"--[a-z][a-z-]+", result.output))


def test_phc_takes_the_same_logging_options_as_eido():
    """`peppy phc` was the only subcommand group without them."""
    assert {"--verbosity", "--logging-level", "--dbg"} <= options("phc")
    assert options("phc") == options("eido")
