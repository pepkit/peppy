from typing import Literal

from pydantic import ValidationError
from typing_extensions import deprecated
from ubiquerg import parse_registry_path

from ..const import (
    CONFIG_KEY,
    NAME_KEY,
    SAMPLE_RAW_DICT_KEY,
    SUBSAMPLE_RAW_LIST_KEY,
)
from ..project import Project
from .constants import (
    PEPHUB_NAMESPACE_PROJECTS_PATH,
    PEPHUB_PROJECT_PATH,
    CachedToken,
    RegistryPath,
    ResponseStatusCodes,
)
from .exceptions import (
    IncorrectQueryStringError,
    ResponseError,
)
from .helpers import MessageHandler, RequestManager, save_pep
from .models import (
    ProjectAnnotationModel,
    ProjectDict,
    ProjectUploadData,
    SearchReturnModel,
)
from .modules.sample import PEPHubSample
from .modules.view import PEPHubView
from .pephub_oauth.models import PEPHubDeviceTokenResponse
from .pephub_oauth.pephub_oauth import PEPHubAuth, SignIn
from .schemas.schema import PEPHubSchema


class PEPHubClient(RequestManager):
    def __init__(self) -> None:
        super().__init__(SignIn())

        self.__view = PEPHubView(self.sign_in)
        self.__sample = PEPHubSample(self.sign_in)
        self.__schema = PEPHubSchema(self.sign_in)

    @property
    def view(self) -> PEPHubView:
        return self.__view

    @property
    def sample(self) -> PEPHubSample:
        return self.__sample

    @property
    def schema(self) -> PEPHubSchema:
        return self.__schema

    def login(self, token: str | None = None, url: str | None = None) -> None:
        """
        Log in to PEPhub.

        Args:
            token: JWT token to register directly. If provided, the browser
                device-code flow is skipped.
            url: Base URL for PEPhub. If provided, overrides the cached/default URL.
        """
        base_url = url or self.connection.base_url
        if token:
            MessageHandler.print_warning("Token provided. Registering...")
            tokens = PEPHubDeviceTokenResponse(jwt_token=token)
        else:
            tokens = PEPHubAuth().login_to_pephub(base_url=base_url)
            if tokens is None:
                return

        self.sign_in.store(
            CachedToken(
                token=tokens.jwt_token,
                refresh_token=tokens.refresh_token,
                base_url=base_url,
            )
        )

    def logout(self) -> None:
        """
        Log out from PEPhub: revoke the sign-in and delete the stored tokens.
        """
        self.sign_in.forget()

    def pull(
        self,
        project_registry_path: str,
        force: bool | None = False,
        zip: bool | None = False,
        output: str | None = None,
    ) -> None:
        """
        Download project locally.

        Args:
            project_registry_path: Project registry path in PEPhub (e.g. databio/base:default).
            force: If project exists, overwrite it.
            zip: If True, save project as zip file.
            output: Path where project will be saved.
        """
        project_dict = self.load_raw_pep(
            registry_path=project_registry_path,
        )

        save_pep(
            project=project_dict,
            reg_path=project_registry_path,
            force=force,
            project_path=output,
            zip=zip,
        )

    def load_project(
        self,
        project_registry_path: str,
        query_param: dict | None = None,
    ) -> Project:
        """
        Load a peppy project from PEPhub as a Project object.

        Args:
            project_registry_path: Registry path of the project.
            query_param: Query parameters used in the get request.

        Returns:
            The peppy project.
        """
        raw_pep = self.load_raw_pep(project_registry_path, query_param)
        peppy_project = Project().from_dict(raw_pep)
        return peppy_project

    def push(
        self,
        cfg: str,
        namespace: str,
        name: str | None = None,
        tag: str | None = None,
        is_private: bool | None = False,
        force: bool | None = False,
    ) -> None:
        """
        Push (upload/update) a project to PEPhub using a config/csv path.

        Args:
            cfg: Project config file (YAML) or sample table (CSV/TSV) with one row per
                sample to constitute the project.
            namespace: Namespace.
            name: Project name.
            tag: Project tag.
            is_private: Specifies whether the project should be private.
            force: Force push to the database. Use it to update, or upload a project.
        """
        peppy_project = Project(cfg=cfg)
        self.upload(
            project=peppy_project,
            namespace=namespace,
            name=name,
            tag=tag,
            is_private=is_private,
            force=force,
        )

    def upload(
        self,
        project: Project,
        namespace: str,
        name: str = None,
        tag: str = None,
        is_private: bool = False,
        force: bool = True,
    ) -> None:
        """
        Upload a peppy project to PEPhub.

        Args:
            project: Project object that has to be uploaded to the DB.
            namespace: Namespace.
            name: Project name.
            tag: Project tag.
            is_private: Make project private.
            force: Overwrite project if it exists.
        """
        pep_dict = project.to_dict(
            extended=True,
            orient="records",
        )
        if name:
            pep_dict[CONFIG_KEY][NAME_KEY] = name

        pep_dict["config"] = pep_dict.pop(CONFIG_KEY)
        pep_dict["samples"] = pep_dict.pop(SAMPLE_RAW_DICT_KEY)
        pep_dict["subsamples"] = pep_dict.pop(SUBSAMPLE_RAW_LIST_KEY)
        upload_data = ProjectUploadData(
            pep_dict=pep_dict,
            tag=tag,
            is_private=is_private,
            overwrite=force,
        )
        pephub_response = self.send_request(
            method="POST",
            url=self._build_push_request_url(namespace=namespace),
            json=upload_data.model_dump(),
            cookies=None,
        )
        if pephub_response.status_code == ResponseStatusCodes.ACCEPTED:
            MessageHandler.print_success(
                f"Project '{namespace}/{name}:{upload_data.tag}' was successfully uploaded"
            )
        elif pephub_response.status_code == ResponseStatusCodes.CONFLICT:
            raise ResponseError(
                "Project already exists. Set force to overwrite project."
            )
        elif pephub_response.status_code == ResponseStatusCodes.UNAUTHORIZED:
            raise ResponseError("Unauthorized! Failure in uploading project.")
        elif pephub_response.status_code == ResponseStatusCodes.FORBIDDEN:
            raise ResponseError(
                "User does not have permission to write to this namespace!"
            )
        else:
            raise self.unexpected_response(pephub_response)
        return None

    def find_project(
        self,
        namespace: str,
        query_string: str = "",
        tag: str = None,
        limit: int = 100,
        offset: int = 0,
        filter_by: Literal["submission_date", "last_update_date"] = None,
        start_date: str = None,
        end_date: str = None,
    ) -> SearchReturnModel:
        """
        Find projects in a specific namespace and return a list of PEP annotations.

        Args:
            namespace: Namespace where to search for projects.
            query_string: Search query.
            tag: Project tag.
            limit: Return limit.
            offset: Return offset.
            filter_by: Date filter to use. Options: submission_date, last_update_date.
            start_date: Filter beginning date.
            end_date: Filter end date (if none, today's date is used).

        Returns:
            The search results.
        """
        query_param = {
            "q": query_string,
            "limit": limit,
            "offset": offset,
            "tag": tag,
        }
        if filter_by in ["submission_date", "last_update_date"]:
            query_param["filter_by"] = filter_by
            query_param["filter_start_date"] = start_date
            if end_date:
                query_param["filter_end_date"] = end_date

        url = self._build_project_search_url(
            namespace=namespace,
            query_param=query_param,
        )

        pephub_response = self.send_request(
            method="GET",
            url=url,
            json=None,
            cookies=None,
        )
        if pephub_response.status_code == ResponseStatusCodes.OK:
            decoded_response = self.decode_response(pephub_response, output_json=True)
            project_list = []
            for project_found in decoded_response["results"]:
                project_list.append(ProjectAnnotationModel(**project_found))
            return SearchReturnModel(**decoded_response)
        raise self.unexpected_response(pephub_response)

    @deprecated("This method is deprecated. Use load_raw_pep instead.")
    def _load_raw_pep(
        self,
        registry_path: str,
        jwt_data: str | None = None,
        query_param: dict | None = None,
    ) -> dict:
        """
        Request PEPhub and return the requested project as a Project object.

        !!! This method is deprecated. Use load_raw_pep instead. !!!

        Args:
            registry_path: Project namespace, eg. "geo/GSE124224:tag".
            jwt_data: JWT token for authorization.
            query_param: Optional variables to be passed to PEPhub.

        Returns:
            Raw project in dict.
        """
        return self.load_raw_pep(registry_path, query_param)

    def load_raw_pep(
        self,
        registry_path: str,
        query_param: dict | None = None,
    ) -> dict:
        """
        Request PEPhub and return the requested project as a Project object.

        Args:
            registry_path: Project namespace, eg. "geo/GSE124224:tag".
            query_param: Optional variables to be passed to PEPhub.

        Returns:
            Raw project in dict.
        """
        query_param = query_param or {}
        query_param["raw"] = "true"

        self._set_registry_data(registry_path)
        pephub_response = self.send_request(
            method="GET",
            url=self._build_pull_request_url(query_param=query_param),
            cookies=None,
        )
        if pephub_response.status_code == ResponseStatusCodes.OK:
            decoded_response = self.decode_response(pephub_response, output_json=True)
            correct_proj_dict = ProjectDict(**decoded_response)

            # This step is necessary because of this issue: https://github.com/pepkit/pephub/issues/124
            return correct_proj_dict.model_dump(by_alias=True)

        if pephub_response.status_code == ResponseStatusCodes.NOT_EXIST:
            raise ResponseError(
                f"'{registry_path}' does not exist, or you are unauthorized."
            )
        if pephub_response.status_code == ResponseStatusCodes.INTERNAL_ERROR:
            raise ResponseError(
                f"Internal server error. Unexpected return value. Error: {pephub_response.status_code}"
            )
        raise self.unexpected_response(pephub_response)

    def _set_registry_data(self, query_string: str) -> None:
        """
        Parse the provided query string to extract project name, sample name, etc.

        Args:
            query_string: Passed by the user. Contains information needed to locate
                the project.
        """
        try:
            self.registry_path = RegistryPath(**parse_registry_path(query_string))
        except (ValidationError, TypeError):
            raise IncorrectQueryStringError(query_string=query_string)

    def _build_pull_request_url(self, query_param: dict = None) -> str:
        """
        Build the request for getting projects from pephub.

        Args:
            query_param: Dict of parameters used in the query string.

        Returns:
            URL string.
        """
        query_param = query_param or {}
        query_param["tag"] = self.registry_path.tag

        return self._build_url(
            PEPHUB_PROJECT_PATH,
            namespace=self.registry_path.namespace,
            project=self.registry_path.item,
        ) + self.parse_query_param(query_param)

    def _build_project_search_url(
        self, namespace: str, query_param: dict = None
    ) -> str:
        """
        Build the request for searching projects from pephub.

        Args:
            namespace: Namespace to search in.
            query_param: Dict of parameters used in the query string.

        Returns:
            URL string.
        """
        return self._build_url(
            PEPHUB_NAMESPACE_PROJECTS_PATH, namespace=namespace
        ) + self.parse_query_param(query_param)

    def _build_push_request_url(self, namespace: str) -> str:
        """
        Build the project upload request used in pephub.

        Args:
            namespace: Namespace where the project will be uploaded.

        Returns:
            URL string.
        """
        return self._build_url(
            f"{PEPHUB_NAMESPACE_PROJECTS_PATH}/json", namespace=namespace
        )
