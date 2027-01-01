from typer.main import get_command

from peppy.cli import app


def options(name: str) -> set[str]:
    """The options a subcommand group takes."""
    group = get_command(app).commands[name]
    return {opt for param in group.params for opt in param.opts}


def test_phc_takes_the_same_logging_options_as_eido():
    """`peppy phc` was the only subcommand group without them."""
    assert {"--verbosity", "--logging-level", "--dbg"} <= options("phc")
    assert options("phc") == options("eido")
