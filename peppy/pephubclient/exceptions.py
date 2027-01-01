class BasePephubclientException(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)


class IncorrectQueryStringError(BasePephubclientException):
    def __init__(self, query_string: str | None = None) -> None:
        self.query_string = query_string
        super().__init__(
            f"PEP data with passed namespace and project ({self.query_string}) name not found."
        )


class ResponseError(BasePephubclientException):
    default_message = "The response looks incorrect and must be verified manually."

    def __init__(self, message: str | None = None) -> None:
        self.message = message
        super().__init__(self.message or self.default_message)


class PEPExistsError(BasePephubclientException):
    default_message = (
        "PEP already exists. Change location, delete previous PEP, or set force argument "
        "to overwrite previous PEP"
    )

    def __init__(self, message: str | None = None) -> None:
        self.message = message
        super().__init__(self.message or self.default_message)


class FileDoesNotExistError(BasePephubclientException):
    default_message = "File does not exist."

    def __init__(self, message: str | None = None) -> None:
        self.message = message
        super().__init__(self.message or self.default_message)


class SignInNotWritableError(BasePephubclientException, OSError):
    """The folder holding the stored PEPhub sign-in cannot be written."""

    def __init__(self, folder: str, reason: object = "") -> None:
        self.folder = folder
        super().__init__(
            f"Cannot write the PEPhub sign-in in '{folder}': {reason}. "
            "Set PH_HOME to a folder you can write to."
        )


class RateLimitError(ResponseError):
    """PEPhub refused the call because a rate limit was reached."""

    def __init__(self, message: str | None = None, retry_after: int | None = None):
        self.retry_after = retry_after
        super().__init__(message)
