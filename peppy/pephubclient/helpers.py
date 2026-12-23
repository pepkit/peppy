import json
import logging
import os
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Literal
from urllib.parse import quote, urlencode

import pandas as pd
import requests
import typer
import yaml
from pydantic import ValidationError
from requests.exceptions import ConnectionError
from ubiquerg import parse_registry_path

from ..const import (
    CFG_SAMPLE_TABLE_KEY,
    CFG_SUBSAMPLE_TABLE_KEY,
    CONFIG_KEY,
    DESC_KEY,
    NAME_KEY,
    SAMPLE_RAW_DICT_KEY,
    SUBSAMPLE_RAW_LIST_KEY,
)
from ..project import Project
from .connection import Connection, resolve_connection
from .constants import SIGN_IN_EXPIRED, RegistryPath, Renewal, ResponseStatusCodes
from .exceptions import (
    BasePephubclientException,
    PEPExistsError,
    RateLimitError,
    ResponseError,
    SignInNotWritableError,
)
from .files_manager import FilesManager
from .models import ProjectDict
from .pacing import ANONYMOUS_PER_MINUTE, PACER, SIGNED_IN_PER_MINUTE

if TYPE_CHECKING:
    from .pephub_oauth.pephub_oauth import SignIn

_LOGGER = logging.getLogger(__name__)

# Connect and read timeouts in seconds; big projects take a while to arrive.
REQUEST_TIMEOUT: tuple[int, int] = (10, 120)
# Retries after a 429 or 503, and the longest Retry-After worth waiting for.
MAX_RETRIES: int = 3
MAX_RETRY_WAIT: int = 60
# Tokens stored by other processes to try before giving up on the sign-in.
MAX_ADOPTIONS: int = 2


def error_detail(response: requests.Response) -> tuple[str | None, str | None]:
    """
    Read the error code and message from a PEPhub error answer.

    PEPhub sends access errors as `{"detail": {"error": ..., "message": ...}}`.
    Other errors, older servers and nginx send a plain-string `detail`, or HTML.

    Args:
        response: The answer.

    Returns:
        (code, message); either may be None.
    """
    try:
        body = response.json()
    except ValueError:
        return None, None
    detail = body.get("detail") if isinstance(body, dict) else None
    if isinstance(detail, dict):
        return detail.get("error"), detail.get("message")
    if isinstance(detail, str):
        return None, detail
    return None, None


def retry_after(response: requests.Response) -> int | None:
    """The Retry-After header in seconds, or None if it is missing or not a number."""
    try:
        return max(0, int(float(response.headers.get("Retry-After"))))
    except (TypeError, ValueError):
        return None


class RequestManager:
    """Base for every class that calls PEPhub. Every call goes through send_request."""

    def __init__(self, sign_in: "SignIn | None" = None) -> None:
        """
        Args:
            sign_in: The sign-in to send, shared with the other clients. None
                calls anonymously (the sign-in routes themselves).
        """
        self.sign_in = sign_in

    @property
    def connection(self) -> Connection:
        """Where to call PEPhub, and the headers to send."""
        if self.sign_in is None:
            return resolve_connection(None)
        return self.sign_in.connection

    def _build_url(self, path_template: str, **segments: str) -> str:
        """
        Build a URL on this client's server, URL-encoding each segment.

        Args:
            path_template: Path with `{name}` placeholders.
            **segments: Values for the placeholders.

        Returns:
            URL string.
        """
        quoted = {k: quote(str(v), safe="") for k, v in segments.items()}
        return self.connection.base_url + path_template.format(**quoted)

    def send_request(
        self,
        method: str,
        url: str,
        headers: dict | None = None,
        cookies: dict | None = None,
        params: dict | None = None,
        json: dict | list | None = None,
    ) -> requests.Response:
        """
        Call PEPhub. Every request goes through here.

        - Calls are paced to stay under PEPhub's per-minute limits.
        - 429 `rate_limited`, or 503 with a Retry-After: wait and retry, at most
          3 times, if the wait is 60 s or less. Otherwise a 429 raises
          RateLimitError and a 503 is returned.
        - 401 `invalid_token` on a signed-in call: renew the sign-in and repeat
          the call. A token another process stored is adopted first and, if
          PEPhub refuses that one too, refreshed in turn.

        Args:
            method: HTTP method.
            url: Full URL.
            headers: Headers to send on top of the connection's.
            cookies: Cookies.
            params: Query parameters.
            json: JSON body.

        Returns:
            The answer, for the caller to check its status.

        Raises:
            RateLimitError: A rate limit was reached and waiting is not worth it.
            ResponseError: The sign-in has expired and cannot be refreshed.
        """
        retries = 0
        refreshed = False
        adoptions = 0
        while True:
            if self.sign_in is not None:  # sign-in calls are few and not paced
                PACER.wait(
                    SIGNED_IN_PER_MINUTE
                    if self.sign_in.signed_in
                    else ANONYMOUS_PER_MINUTE
                )
            response = requests.request(
                method=method,
                url=url,
                headers={**self.connection.headers, **(headers or {})},
                cookies=cookies,
                params=params,
                json=json,
                timeout=REQUEST_TIMEOUT,
            )
            status = response.status_code
            if status in (
                ResponseStatusCodes.TOO_MANY_REQUESTS,
                ResponseStatusCodes.SERVICE_UNAVAILABLE,
            ):
                wait = self._retry_wait(response, retries)
                if wait is None:
                    if status == ResponseStatusCodes.TOO_MANY_REQUESTS:
                        raise self._rate_limit_error(response)
                    return response
                if status == ResponseStatusCodes.TOO_MANY_REQUESTS:
                    _LOGGER.warning(f"PEPhub rate limit reached, waiting {wait} s")
                else:
                    _LOGGER.warning(f"PEPhub is busy, waiting {wait} s")
                time.sleep(wait)
                retries += 1
                continue
            if status == ResponseStatusCodes.UNAUTHORIZED and self._token_refused(
                response
            ):
                renewal = None if refreshed else self.sign_in.renew()
                if renewal is Renewal.REFRESHED:
                    refreshed = True
                elif renewal is Renewal.ADOPTED and adoptions < MAX_ADOPTIONS:
                    # The adopted token may be stale too; the next renewal
                    # refreshes it, because it is now the one on disk.
                    adoptions += 1
                else:
                    raise ResponseError(SIGN_IN_EXPIRED)
                continue
            return response

    @staticmethod
    def _retry_wait(response: requests.Response, retries: int) -> int | None:
        """Seconds to wait before retrying a 429 or 503, or None to stop."""
        if retries >= MAX_RETRIES:
            return None
        wait = retry_after(response)
        if response.status_code == ResponseStatusCodes.TOO_MANY_REQUESTS:
            code, _ = error_detail(response)
            # nginx's own 429 has no error code: treat it as rate_limited.
            if code not in (None, "rate_limited"):
                return None
            if wait is None:
                wait = 2**retries
        if wait is None or wait > MAX_RETRY_WAIT:
            return None
        return wait

    def _rate_limit_error(self, response: requests.Response) -> RateLimitError:
        """The error to raise for a 429 that will not be retried."""
        _, message = error_detail(response)
        wait = retry_after(response)
        text = message or "PEPhub rate limit reached."
        if not message and wait is not None:
            text += f" Try again in {wait} seconds."
        if self.sign_in is not None and not self.sign_in.signed_in:
            text += " Run 'peppy phc login' to sign in."
        return RateLimitError(text, retry_after=wait)

    def _token_refused(self, response: requests.Response) -> bool:
        """Whether PEPhub refused the token this call sent: expired, revoked, or not PEPhub's."""
        if self.sign_in is None or not self.sign_in.signed_in:
            return False
        code, message = error_detail(response)
        return code == "invalid_token" or message == "JWT has expired"

    @staticmethod
    def unexpected_response(response: requests.Response) -> ResponseError:
        """
        The error for a status the call site does not expect.

        Args:
            response: The answer.

        Returns:
            A ResponseError naming the status and the server's message.
        """
        _, message = error_detail(response)
        text = f"Unexpected return value. Error: {response.status_code}"
        return ResponseError(f"{text}. {message}" if message else text)

    @staticmethod
    def decode_response(
        response: requests.Response, encoding: str = "utf-8", output_json: bool = False
    ) -> str | dict:
        """
        Decode the response from PEPhub and pack the returned data into appropriate model.

        Args:
            response: Response from PEPhub.
            encoding: Response encoding.
            output_json: If True, return response in json format.

        Returns:
            Response data as an instance of correct model.
        """
        try:
            if output_json:
                return response.json()
            else:
                return response.content.decode(encoding)
        except json.JSONDecodeError as err:
            raise ResponseError(f"Error in response encoding format: {err}")

    @staticmethod
    def parse_query_param(pep_variables: dict) -> str:
        """
        Parse the variables passed by the user to match the format specified
        by the PEPhub API for query parameters.

        Args:
            pep_variables: Dict of query parameters.

        Returns:
            PEPHubClient variables transformed into string in correct format.
        """
        return "?" + urlencode(pep_variables)


class MessageHandler:
    """
    Class holding print function in different colors.
    """

    RED = 9
    YELLOW = 11
    GREEN = 40

    @staticmethod
    def print_error(text: str) -> None:
        print(f"\033[38;5;9m{text}\033[0m")

    @staticmethod
    def print_success(text: str) -> None:
        print(f"\033[38;5;40m{text}\033[0m")

    @staticmethod
    def print_warning(text: str) -> None:
        print(f"\033[38;5;11m{text}\033[0m")


def call_client_func(func: Callable[..., Any], **kwargs) -> Any:
    """
    Call a function for the command line: print its error and exit with 1.

    Args:
        func: The function to call.
        **kwargs: The keyword arguments to pass to the function.

    Returns:
        The result of the function call.
    """
    try:
        return func(**kwargs)
    except ConnectionError as err:
        MessageHandler.print_error(f"Failed to connect to server. Try later. {err}")
    except ResponseError as err:
        MessageHandler.print_error(f"{err}")
    except PEPExistsError as err:
        MessageHandler.print_warning(f"PEP already exists. {err}")
    except SignInNotWritableError as err:
        MessageHandler.print_error(f"{err}")
    except OSError as err:
        MessageHandler.print_error(f"{err}")
    raise typer.Exit(1)


def is_registry_path(input_string: str) -> bool:
    """
    Check if input is a registry path to pephub.

    Args:
        input_string: Path to the PEP (or registry path).

    Returns:
        True if input is a registry path.
    """
    if input_string.endswith(".yaml"):
        return False
    try:
        RegistryPath(**parse_registry_path(input_string))
    except (ValidationError, TypeError):
        return False
    return True


def unwrap_registry_path(input_string: str) -> RegistryPath:
    """
    Unwrap registry path from string.

    Args:
        input_string: Path to the PEP (or registry path).

    Returns:
        RegistryPath object.
    """
    return RegistryPath(**parse_registry_path(input_string))


def _build_filename(registry_path: RegistryPath) -> str:
    """
    Take a query string and create the output filename to save the project to.

    Args:
        registry_path: Query string that was used to find the project.

    Returns:
        Filename uniquely identifying the project.
    """
    filename = "_".join(filter(bool, [registry_path.namespace, registry_path.item]))
    if registry_path.tag:
        filename += f"_{registry_path.tag}"
    return filename


def _save_zip_pep(project: dict, zip_filepath: str, force: bool = False) -> None:
    """
    Zip and save a project.

    Args:
        project: Peppy project to zip.
        zip_filepath: Path to save zip file.
        force: Overwrite project if it exists.
    """
    content_to_zip = {}
    config = project[CONFIG_KEY]
    project_name = config[NAME_KEY]

    if project[SAMPLE_RAW_DICT_KEY] is not None:
        config[CFG_SAMPLE_TABLE_KEY] = ["sample_table.csv"]
        content_to_zip["sample_table.csv"] = pd.DataFrame(
            project[SAMPLE_RAW_DICT_KEY]
        ).to_csv(index=False)

    if project[SUBSAMPLE_RAW_LIST_KEY] is not None:
        if not isinstance(project[SUBSAMPLE_RAW_LIST_KEY], list):
            config[CFG_SUBSAMPLE_TABLE_KEY] = ["subsample_table1.csv"]
            content_to_zip["subsample_table1.csv"] = pd.DataFrame(
                project[SUBSAMPLE_RAW_LIST_KEY]
            ).to_csv(index=False)
        else:
            config[CFG_SUBSAMPLE_TABLE_KEY] = []
            for number, file in enumerate(project[SUBSAMPLE_RAW_LIST_KEY]):
                file_name = f"subsample_table{number + 1}.csv"
                config[CFG_SUBSAMPLE_TABLE_KEY].append(file_name)
                content_to_zip[file_name] = pd.DataFrame(file).to_csv(index=False)

    content_to_zip[f"{project_name}_config.yaml"] = yaml.dump(config, indent=4)
    FilesManager.save_zip_file(content_to_zip, file_path=zip_filepath, force=force)

    MessageHandler.print_success(f"Project was saved successfully -> {zip_filepath}")
    return None


def _save_unzipped_pep(
    project_dict: dict, folder_path: str, force: bool = False
) -> None:
    """
    Save unzipped project to specified folder.

    Args:
        project_dict: Raw pep project.
        folder_path: Path to save project.
        force: Overwrite project if it exists.
    """

    def full_path(fn: str) -> str:
        return os.path.join(folder_path, fn)

    project_name = project_dict[CONFIG_KEY][NAME_KEY]
    sample_table_filename = "sample_table.csv"
    yaml_full_path = full_path(f"{project_name}_config.yaml")
    sample_full_path = full_path(sample_table_filename)
    if not force:
        extant = [p for p in [yaml_full_path, sample_full_path] if os.path.isfile(p)]
        if extant:
            raise PEPExistsError(f"{len(extant)} file(s) exist(s): {', '.join(extant)}")

    config_dict = project_dict.get(CONFIG_KEY)
    config_dict[NAME_KEY] = project_name
    config_dict[DESC_KEY] = project_dict[CONFIG_KEY][DESC_KEY]
    config_dict["sample_table"] = sample_table_filename

    sample_pandas = pd.DataFrame(project_dict.get(SAMPLE_RAW_DICT_KEY, {}))

    subsample_list = [
        pd.DataFrame(sub_a) for sub_a in project_dict.get(SUBSAMPLE_RAW_LIST_KEY) or []
    ]

    filenames = []
    for idx, subsample in enumerate(subsample_list):
        fn = f"subsample_table{idx + 1}.csv"
        filenames.append(fn)
        FilesManager.save_pandas(subsample, full_path(fn), not_force=False)
    config_dict["subsample_table"] = filenames

    FilesManager.save_yaml(config_dict, yaml_full_path, not_force=False)
    FilesManager.save_pandas(sample_pandas, sample_full_path, not_force=False)

    if config_dict.get("subsample_table"):
        for number, subsample in enumerate(subsample_list):
            FilesManager.save_pandas(
                subsample,
                os.path.join(folder_path, config_dict["subsample_table"][number]),
                not_force=False,
            )

    MessageHandler.print_success(f"Project was saved successfully -> {folder_path}")
    return None


def save_pep(
    project: dict | Project,
    reg_path: str = None,
    force: bool = False,
    project_path: str | None = None,
    zip: bool = False,
) -> None:
    """
    Save project locally.

    Args:
        project: PEP dictionary (raw project).
        reg_path: Project registry path in PEPhub (e.g. databio/base:default). If not
            provided, a folder will be created with just the project name.
        force: Overwrite project if it exists.
        project_path: Path where project will be saved. By default, it will be saved in
            the current directory.
        zip: If True, save project as zip file.
    """
    if isinstance(project, Project):
        project = project.to_dict(extended=True, orient="records")

    project = ProjectDict(**project).model_dump(by_alias=True)

    if not project_path:
        project_path = os.getcwd()

    if reg_path:
        file_name = _build_filename(RegistryPath(**parse_registry_path(reg_path)))
    else:
        file_name = project[CONFIG_KEY][NAME_KEY]

    if zip:
        _save_zip_pep(
            project,
            zip_filepath=f"{os.path.join(project_path, file_name)}.zip",
            force=force,
        )
        return None

    folder_path = FilesManager.create_project_folder(
        parent_path=project_path, folder_name=file_name
    )
    _save_unzipped_pep(project, folder_path, force=force)


def open_schema(file_path: str | Path) -> dict:
    """
    Open schema file that is saved in yaml or json format.

    Args:
        file_path: Path to the schema file.

    Returns:
        File object in dict format.

    Raises:
        FileNotFoundError: If the file doesn't exist.
    """
    if isinstance(file_path, str):
        file_path = Path(file_path)

    if not file_path.is_file():
        raise FileNotFoundError(
            f"Provided schema file doesn't exist. File path: `{str(file_path)}`"
        )

    if file_path.suffix == ".yaml" or file_path.suffix == ".yml":
        with open(file_path, "r") as file:
            data = yaml.safe_load(file)

    elif file_path.suffix == ".json":
        with open(file_path, "r") as file:
            data = json.load(file)
    else:
        raise BasePephubclientException(
            f"Incorrect file format provided: '{file_path.suffix}'. "
            "Only yaml and json formats are supported."
        )

    return data


def save_schema(
    file_path: str | Path,
    schema_obj: dict,
    format: Literal["json", "yaml"] = "yaml",
) -> None:
    """
    Save dict object as file in json or yaml format.

    Args:
        file_path: Path to the file.
        schema_obj: Content to be saved in the file.
        format: Format in which the file should be saved on disc.
    """
    if format == "yaml":
        schema_obj = yaml.dump(schema_obj)

    elif format == "json":
        schema_obj = json.dumps(schema_obj, indent=4)
    else:
        raise BasePephubclientException(f"Incorrect format provided: '{format}'")

    with open(file_path, "w") as file:
        file.write(schema_obj)


def schema_path_converter(schema_path: str) -> tuple[str, str, str]:
    """
    Convert schema path to namespace, name, and version.

    Args:
        schema_path: Schema path that has the structure "namespace/name.yaml".

    Returns:
        Tuple of (namespace, name, version).
    """
    if "/" in schema_path:
        namespace, name_tag = schema_path.split("/")
        if ":" in name_tag:
            name, version = name_tag.split(":")
            return namespace, name, version

        return namespace, name_tag, "latest"
    raise BasePephubclientException(f"Error in: '{schema_path}'")
