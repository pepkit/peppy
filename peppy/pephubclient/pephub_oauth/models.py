from pydantic import BaseModel


class InitializeDeviceCodeResponse(BaseModel):
    device_code: str
    auth_url: str


class PEPHubDeviceTokenResponse(BaseModel):
    """A sign-in: from the device login, or from a token refresh."""

    jwt_token: str
    refresh_token: str | None = None
