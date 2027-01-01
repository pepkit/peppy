# How to upgrade to peppy 0.50

Starting with version 0.50, `peppy` includes `eido` (validation and conversion) and `pephubclient` (the PEPhub client). One package now does the work of three. The separate `eido` and `pephubclient` packages will get no further updates.

## Install

```bash
pip uninstall eido pephubclient
pip install --upgrade peppy
```

Uninstalling `eido` matters: `eido` and `peppy` register filters with the same names, so with both installed you can't tell which one runs. `peppy` warns you if it finds both. If another tool you use still does `import eido`, keep it until that tool is updated.

You need Python 3.10 or newer (3.11 from peppy 0.51) and pandas 2.2 or newer.

## Change your imports

| Before | Now |
|---|---|
| `import eido` | `import peppy.eido` |
| `from eido import validate_project` | `from peppy.eido import validate_project` |
| `from pephubclient import PEPHubClient` | `from peppy.pephubclient import PEPHubClient` |

`import peppy` and everything in it work as before.

## Change your commands

| Before | Now |
|---|---|
| `eido validate` | `peppy eido validate` |
| `eido convert` | `peppy eido convert` |
| `eido inspect` | `peppy eido inspect` |
| `phc login` | `peppy phc login` |
| `phc pull` | `peppy phc pull` |
| `phc push` | `peppy phc push` |

You do not need to sign in to PEPhub again: `peppy phc` uses the same sign-in file as `phc`.

## Check your scripts

- `peppy eido validate` prints a summary of the errors and exits with code 1 when validation fails.
- `peppy phc` commands exit with code 1 when they fail. `phc` printed the error and exited with 0.
- The PEPhub client now keeps to PEPhub's rate limits. It waits and tries again after a short limit, and raises `RateLimitError` if the wait is over a minute. Signing in raises your limits.

## Custom filters

A package that adds its own filters needs no change. The entry point group is still `pep.filters`.
