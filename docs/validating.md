# How to validate a PEP

`peppy` can check a PEP against a schema: either the generic PEP schema, or one you write for a specific analysis. This used to be a separate package called `eido`; since version 0.50 it is part of `peppy`.

From the command line:

```bash
peppy eido validate project_config.yaml --schema schema.yaml
```

The command exits with code 1 if the PEP is not valid. From Python:

```python
from peppy import Project
from peppy.eido import validate_project

validate_project(Project("project_config.yaml"), "schema.yaml")
```

`validate_project` raises `EidoValidationError` if the PEP is not valid.

The [eido documentation](/eido/) explains how to write your own schema and how to convert a PEP to other formats. Where it says `eido`, use `peppy eido` on the command line and `peppy.eido` in Python.
