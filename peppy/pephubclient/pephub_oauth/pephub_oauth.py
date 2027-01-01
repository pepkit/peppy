import json
import os
import time

import requests
from pydantic import BaseModel

from ..connection import normalize_base_url, resolve_connection
from ..constants import (
    DEFAULT_BASE_URL,
    PATH_TO_TOKEN_FILE,
    SIGN_IN_EXPIRED,
    CachedToken,
    Renewal,
    ResponseStatusCodes,
)
from ..exceptions import ResponseError, SignInNotWritableError
from ..files_manager import FilesManager
from ..helpers import MessageHandler, RequestManager
from ..pephub_oauth.const import (
    DEVICE_INIT_PATH,
    DEVICE_LOGIN_TIMEOUT_SECONDS,
    DEVICE_POLL_SECONDS,
    DEVICE_TOKEN_PATH,
    TOKEN_REFRESH_PATH,
    TOKEN_REVOKE_PATH,
)
from ..pephub_oauth.exceptions import (
    PEPHubResponseException,
    PEPHubTokenExchangeException,
)
from ..pephub_oauth.models import (
    InitializeDeviceCodeResponse,
    PEPHubDeviceTokenResponse,
)


class SignIn:
    """
    The stored PEPhub sign-in (`jwt.toml`) and the connection built from it.

    A PEPHubClient and its sub-clients share one, so a token refreshed by any
    of them is sent by all of them.
    """

    def __init__(self, path: str | None = None) -> None:
        """
        Args:
            path: The token file. Default: `$PH_HOME/jwt.toml`.
        """
        self.path = path or PATH_TO_TOKEN_FILE
        self._spent: set[str] = set()  # refresh tokens this process has used
        self._use(FilesManager.load_token_data(self.path))

    def _use(self, stored: CachedToken) -> None:
        self.stored = stored
        self.connection = resolve_connection(stored)

    @property
    def signed_in(self) -> bool:
        """Whether calls send a token."""
        return "Authorization" in self.connection.headers

    def store(self, stored: CachedToken) -> None:
        """Save a sign-in and send it from now on."""
        FilesManager.save_token_data(self.path, stored)
        self._use(stored)

    def renew(self) -> Renewal | None:
        """
        Make the sign-in usable again after PEPhub refused its token.

        Refresh tokens rotate: the old one stops working, and using it again
        revokes the sign-in. So only one process or thread refreshes at a time.
        A process that finds a newer pair already on disk adopts it instead of
        refreshing. An adopted pair may itself be stale, so the caller asks
        again, and that second call refreshes it. A pair for another server is
        not adopted, because the caller repeats its call to the same server.

        The refresh token is sent only while the lock is held and the folder can
        be written. Otherwise the new pair would be lost, and the next use of
        the old one would revoke the sign-in.

        Returns:
            How the sign-in was renewed, or None if nothing is left to try.

        Raises:
            ResponseError: PEPhub refused the refresh token.
            SignInNotWritableError: The new pair cannot be stored.
        """
        refused = self.stored.token
        with FilesManager.lock(self.path) as lock_error:
            on_disk = FilesManager.load_token_data(self.path)
            # A spent pair is still on disk if the one that replaced it could not
            # be saved.
            if (
                on_disk.token
                and on_disk.token != refused
                and on_disk.refresh_token not in self._spent
            ):
                if normalize_base_url(on_disk.base_url) != normalize_base_url(
                    self.stored.base_url
                ):
                    return None
                self._use(on_disk)
                return Renewal.ADOPTED if self.signed_in else None
            if not self.stored.refresh_token:
                return None
            if lock_error:
                raise SignInNotWritableError(
                    os.path.dirname(self.path) or ".", lock_error
                ) from lock_error
            FilesManager.check_token_can_be_saved(self.path)
            spent = self.stored.refresh_token
            tokens = PEPHubAuth().refresh(self.connection.base_url, spent)
            self._spent.add(spent)
            # Use the new pair first: if saving fails after all, such as on a
            # full disk, this process must not send the old one again.
            self._use(
                self.stored.model_copy(
                    update={
                        "token": tokens.jwt_token,
                        "refresh_token": tokens.refresh_token,
                    }
                )
            )
            FilesManager.save_token_data(self.path, self.stored)
            return Renewal.REFRESHED

    def refresh(self) -> bool:
        """
        Renew the sign-in. See `renew`, which says how it was renewed.

        Returns:
            False if there was nothing left to try.
        """
        return self.renew() is not None

    def forget(self) -> None:
        """
        Revoke the refresh token on PEPhub and delete the stored sign-in.

        Raises:
            SignInNotWritableError: The stored sign-in could not be deleted.
        """
        if self.stored.refresh_token:
            try:
                PEPHubAuth().revoke(
                    normalize_base_url(self.stored.base_url), self.stored.refresh_token
                )
            except (requests.RequestException, ResponseError) as err:
                MessageHandler.print_warning(
                    f"Could not revoke the sign-in on PEPhub: {err}"
                )
        try:
            FilesManager.delete_file_if_exists(self.path)
        except OSError as err:
            raise SignInNotWritableError(
                os.path.dirname(self.path) or ".", err
            ) from err
        self._use(CachedToken())


class PEPHubAuth(RequestManager):
    """
    Class responsible for authorization to PEPhub. Its calls send no token.
    """

    def login_to_pephub(
        self, base_url: str | None = None
    ) -> PEPHubDeviceTokenResponse | None:
        """
        Sign in with the device flow: print a link, then wait for the user.

        Args:
            base_url: PEPhub base URL.

        Returns:
            The new tokens, or None if the user did not sign in in time.
        """
        self._base_url = (base_url or DEFAULT_BASE_URL).rstrip("/") + "/"
        pephub_response = self._request_pephub_for_device_code()
        print(
            f"User verification code: {pephub_response.device_code}, please go to the website: "
            f"{pephub_response.auth_url} to authenticate."
        )

        deadline = time.monotonic() + DEVICE_LOGIN_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            time.sleep(DEVICE_POLL_SECONDS)
            try:
                tokens = self._exchange_device_code_on_token(
                    pephub_response.device_code
                )
            except PEPHubTokenExchangeException:
                continue
            except PEPHubResponseException:  # PEPhub has dropped the code
                break
            MessageHandler.print_success("Successfully logged in!")
            return tokens

        MessageHandler.print_warning("You are not logged in")
        return None

    def refresh(self, base_url: str, refresh_token: str) -> PEPHubDeviceTokenResponse:
        """
        Trade a refresh token for a new token and a new refresh token.

        Args:
            base_url: PEPhub base URL, ending with "/".
            refresh_token: The current refresh token. It stops working.

        Returns:
            The new pair.

        Raises:
            ResponseError: PEPhub refused the refresh token.
        """
        response = self.send_request(
            method="POST",
            url=f"{base_url}{TOKEN_REFRESH_PATH}",
            json={"refresh_token": refresh_token},
        )
        if 400 <= response.status_code < 500:
            # Unknown (PEPhub restarted), expired (60 days), or revoked.
            raise ResponseError(SIGN_IN_EXPIRED)
        if response.status_code != ResponseStatusCodes.OK:
            raise self.unexpected_response(response)
        return PEPHubDeviceTokenResponse(**response.json())

    def revoke(self, base_url: str, refresh_token: str) -> None:
        """
        Revoke a refresh token on PEPhub.

        Args:
            base_url: PEPhub base URL, ending with "/".
            refresh_token: The refresh token to revoke.
        """
        response = self.send_request(
            method="POST",
            url=f"{base_url}{TOKEN_REVOKE_PATH}",
            json={"refresh_token": refresh_token},
        )
        if response.status_code != ResponseStatusCodes.ACCEPTED:
            raise self.unexpected_response(response)

    def _request_pephub_for_device_code(self) -> InitializeDeviceCodeResponse:
        """
        Request a device code from pephub.
        """
        response = self.send_request(
            method="POST",
            url=f"{self._base_url}{DEVICE_INIT_PATH}",
        )
        return self._handle_pephub_response(response, InitializeDeviceCodeResponse)

    def _exchange_device_code_on_token(
        self, device_code: str
    ) -> PEPHubDeviceTokenResponse:
        """
        Send a request with a device code to pephub in order to exchange it for a JWT.

        Args:
            device_code: Device code that was generated by pephub.

        Returns:
            The JWT token and, from newer servers, a refresh token.
        """
        response = self.send_request(
            method="POST",
            url=f"{self._base_url}{DEVICE_TOKEN_PATH}",
            headers={"device-code": device_code},
        )
        return self._handle_pephub_response(response, PEPHubDeviceTokenResponse)

    @staticmethod
    def _handle_pephub_response(
        response: requests.Response, model: type[BaseModel]
    ) -> BaseModel | InitializeDeviceCodeResponse | PEPHubDeviceTokenResponse:
        """
        Decode the response from PEPhub and pack the returned data into the appropriate model.

        Args:
            response: Response from pephub.
            model: Model that the data will be packed into.

        Returns:
            Response data as an instance of the correct model.
        """
        if response.status_code == 401:
            raise PEPHubTokenExchangeException()
        if response.status_code != 200:
            raise PEPHubResponseException()
        try:
            content = json.loads(PEPHubAuth.decode_response(response))
        except json.JSONDecodeError:
            raise Exception("Something went wrong with PEPhub response")

        return model(**content)
