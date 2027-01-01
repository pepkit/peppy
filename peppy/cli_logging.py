"""Verbosity and logging options shared by the peppy subcommands."""

from logging import CRITICAL, DEBUG, ERROR, INFO, WARN, Logger
from typing import Annotated

import typer
from logmuse import init_logger

from .const import PKG_NAME

# Index = the number given to --verbosity.
LEVEL_BY_VERBOSITY = [ERROR, CRITICAL, WARN, INFO, DEBUG]

DEFAULT_LOGGING_LEVEL = "INFO"

Verbosity = Annotated[
    int | None,
    typer.Option(
        "--verbosity",
        min=0,
        max=len(LEVEL_BY_VERBOSITY) - 1,
        help=f"Choose level of verbosity (default: {None})",
    ),
]

LoggingLevel = Annotated[
    str | None,
    typer.Option(
        "--logging-level",
        help="logging level",
    ),
]

Dbg = Annotated[
    bool,
    typer.Option(
        "--dbg",
        help=f"Turn on debug mode (default: {False})",
    ),
]


def resolve_level(
    verbosity: int | None,
    logging_level: str | None,
    dbg: bool,
) -> str | int:
    """
    The logging level these options ask for.

    Args:
        verbosity: The --verbosity number, or None.
        logging_level: The --logging-level name, or None.
        dbg: Whether --dbg was given.

    Returns:
        A level name or number for the logger.
    """
    if dbg:
        return logging_level or DEBUG
    if verbosity is not None:
        # Verbosity-framed specification trumps logging_level.
        return LEVEL_BY_VERBOSITY[verbosity]
    return DEFAULT_LOGGING_LEVEL


def configure_logging(
    ctx: typer.Context,
    verbosity: int | None,
    logging_level: str | None,
    dbg: bool,
) -> Logger:
    """
    Record the options on the context and set up the package logger.

    Args:
        ctx: The typer context of the subcommand group.
        verbosity: The --verbosity number, or None.
        logging_level: The --logging-level name, or None.
        dbg: Whether --dbg was given.

    Returns:
        The logger every module of the package writes to.
    """
    ctx.obj = {
        "verbosity": verbosity,
        "logging_level": logging_level,
        "dbg": dbg,
    }
    return init_logger(
        name=PKG_NAME,
        level=resolve_level(verbosity, logging_level, dbg),
        devmode=dbg,
    )
