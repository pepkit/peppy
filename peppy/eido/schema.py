import os
import time
from copy import deepcopy
from functools import lru_cache
from logging import getLogger
from urllib.parse import urljoin

from ubiquerg import is_url

from ..utils import load_yaml
from .const import PROP_KEY, SAMPLES_KEY

_LOGGER = getLogger(__name__)

REMOTE_SCHEMA_REUSE_SECONDS = 300


@lru_cache(maxsize=64)
def _download_schema(url: str, period: int) -> dict:
    """
    Download a schema once per period.

    Errors are not remembered, so a page that is not a schema, such as a
    maintenance notice, is an error here.
    """
    schema = load_yaml(url)
    if not isinstance(schema, dict):
        raise TypeError(f"There is no schema at {url}. Got: {type(schema)}")
    return schema


def _load_schema(path: str) -> dict:
    """
    Load one schema file, without its imports.

    Samples are validated one at a time, so a remote schema is reused for a few
    minutes instead of being downloaded for every sample. It expires so that
    long-running servers pick up a changed schema.
    """
    if not is_url(path):
        return load_yaml(path)
    period = int(time.monotonic() // REMOTE_SCHEMA_REUSE_SECONDS)
    # preprocess_schema edits schemas in place, so hand out a copy
    return deepcopy(_download_schema(path, period))


def preprocess_schema(schema_dict: dict) -> dict:
    """
    Preprocess schema before validation for user's convenience.

    Preprocessing includes:
    - renaming 'samples' to '_samples' since in the peppy.Project object
        _samples attribute holds the list of peppy.Samples objects.
    - adding array of strings entry for every string specified to accommodate
        subsamples in peppy.Project

    Args:
        schema_dict: Schema dictionary to preprocess

    Returns:
        Preprocessed schema
    """
    _LOGGER.debug(f"schema ori: {schema_dict}")
    if "project" not in schema_dict[PROP_KEY]:
        _LOGGER.debug("No project section found in schema")

    if SAMPLES_KEY in schema_dict[PROP_KEY]:
        if (
            "items" in schema_dict[PROP_KEY][SAMPLES_KEY]
            and PROP_KEY in schema_dict[PROP_KEY][SAMPLES_KEY]["items"]
        ):
            s_props = schema_dict[PROP_KEY][SAMPLES_KEY]["items"][PROP_KEY]
            for prop, val in s_props.items():
                if "type" in val and val["type"] in ["string", "number", "boolean"]:
                    s_props[prop] = {}
                    s_props[prop]["anyOf"] = [val, {"type": "array", "items": val}]
    else:
        _LOGGER.debug("No samples section found in schema")
    _LOGGER.debug(f"schema processed: {schema_dict}")
    return schema_dict


def read_schema(schema: str | dict) -> list[dict]:
    """
    Safely read schema from YAML-formatted file.

    If the schema imports any other schemas, they will be read recursively.

    Args:
        schema: Path to the schema file or schema in a dict form

    Returns:
        Read schemas

    Raises:
        TypeError: If the schema arg is neither a Mapping nor a file path or
            if the 'imports' sections in any of the schemas is not a list
    """

    def _recursively_read_schemas(
        x: dict, lst: list[dict], parent_folder: str | None
    ) -> list[dict]:
        if "imports" in x:
            if isinstance(x["imports"], list):
                for sch in x["imports"]:
                    if (not is_url(sch)) and (not os.path.isabs(sch)):
                        # resolve relative path
                        if parent_folder and is_url(parent_folder):
                            sch = urljoin(f"{parent_folder}/", sch)
                        elif parent_folder is not None:
                            sch = os.path.normpath(os.path.join(parent_folder, sch))
                        else:
                            _LOGGER.warning(
                                f"The schema contains relative path without known parent folder: {sch}"
                            )
                    lst.extend(read_schema(sch))
            else:
                raise TypeError("In schema the 'imports' section has to be a list")
        lst.append(x)
        return lst

    schema_list = []
    schema_folder = None
    if isinstance(schema, str):
        _LOGGER.debug(f"Reading schema: {schema}")
        schema_folder = os.path.split(schema)[0]
        schema = _load_schema(schema)
    if not isinstance(schema, dict):
        raise TypeError(
            f"schema has to be a dict, path to an existing file or URL to a remote one. "
            f"Got: {type(schema)}"
        )
    return _recursively_read_schemas(schema, schema_list, schema_folder)
