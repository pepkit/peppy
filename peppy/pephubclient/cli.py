import typer

from ..cli_logging import Dbg, LoggingLevel, Verbosity, configure_logging
from .helpers import call_client_func
from .pephubclient import PEPHubClient
from .schemas.schema_cli import schemas_app

app = typer.Typer()


@app.callback()
def common(
    ctx: typer.Context,
    verbosity: Verbosity = None,
    logging_level: LoggingLevel = None,
    dbg: Dbg = False,
):
    configure_logging(ctx, verbosity, logging_level, dbg)


@app.command()
def login(
    token: str = typer.Option(
        None, help="JWT token from PEPhub. If provided, skips the browser login."
    ),
    url: str = typer.Option(
        None, help="Base URL for PEPhub, if not using the default host."
    ),
):
    """
    Login to PEPhub
    """
    call_client_func(PEPHubClient().login, token=token, url=url)


@app.command()
def logout():
    """
    Logout
    """
    call_client_func(PEPHubClient().logout)


@app.command()
def pull(
    project_registry_path: str,
    force: bool = typer.Option(False, help="Overwrite project if it exists."),
    zip: bool = typer.Option(False, help="Save project as zip file."),
    output: str = typer.Option(None, help="Output directory."),
):
    """
    Download and save project locally.
    """
    call_client_func(
        PEPHubClient().pull,
        project_registry_path=project_registry_path,
        force=force,
        output=output,
        zip=zip,
    )


@app.command()
def push(
    cfg: str = typer.Argument(
        ...,
        help="Project config file (YAML) or sample table (CSV/TSV)"
        "with one row per sample to constitute project",
    ),
    namespace: str = typer.Option(..., help="Project namespace"),
    name: str = typer.Option(..., help="Project name"),
    tag: str = typer.Option(None, help="Project tag"),
    force: bool = typer.Option(
        False, help="Force push to the database. Use it to update, or upload project."
    ),
    is_private: bool = typer.Option(False, help="Upload project as private."),
):
    """
    Upload/update project in PEPhub
    """

    call_client_func(
        PEPHubClient().push,
        cfg=cfg,
        namespace=namespace,
        name=name,
        tag=tag,
        is_private=is_private,
        force=force,
    )


app.add_typer(schemas_app, name="schema")
