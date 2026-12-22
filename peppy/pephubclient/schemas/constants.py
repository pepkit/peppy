# Paths below the base URL (see connection.resolve_connection).
PEPHUB_SCHEMA_BASE_PATH: str = "api/v1/schemas/"

PEPHUB_SCHEMA_NEW_SCHEMA_PATH: str = f"{PEPHUB_SCHEMA_BASE_PATH}{{namespace}}/json"
PEPHUB_SCHEMA_NEW_VERSION_PATH: str = (
    f"{PEPHUB_SCHEMA_BASE_PATH}{{namespace}}/{{schema_name}}/versions/json"
)
PEPHUB_SCHEMA_RECORD_PATH: str = (
    f"{PEPHUB_SCHEMA_BASE_PATH}{{namespace}}/{{schema_name}}"
)
PEPHUB_SCHEMA_VERSIONS_PATH: str = (
    f"{PEPHUB_SCHEMA_BASE_PATH}{{namespace}}/{{schema_name}}/versions"
)
PEPHUB_SCHEMA_VERSION_PATH: str = (
    f"{PEPHUB_SCHEMA_BASE_PATH}{{namespace}}/{{schema_name}}/versions/{{version}}"
)

LATEST_VERSION: str = "latest"
