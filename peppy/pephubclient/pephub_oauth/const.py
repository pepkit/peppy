# constants of pephub_auth

DEVICE_INIT_PATH: str = "auth/device/init"
DEVICE_TOKEN_PATH: str = "auth/device/token"
TOKEN_REFRESH_PATH: str = "auth/token/refresh"
TOKEN_REVOKE_PATH: str = "auth/token/revoke"

# PEPhub keeps a device code for 5 minutes.
DEVICE_POLL_SECONDS: int = 2
DEVICE_LOGIN_TIMEOUT_SECONDS: int = 300
