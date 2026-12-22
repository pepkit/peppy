# Package `peppy` Documentation

## Package Overview

The `peppy` package provides a Python interface for working with Portable Encapsulated Projects (PEPs). A PEP is a standardized format for organizing metadata for biological samples and sample-intensive data.

### Key Features

- **Project Management**: Create and manage collections of samples with metadata
- **Sample Access**: Retrieve individual samples and their attributes
- **Amendments**: Activate different project configurations
- **Validation**: Validate projects against schemas

### Installation

```bash
pip install peppy
```

### Quick Example

```python
from peppy import Project

# Initialize with a project config file
prj = Project(cfg="ngs.yaml")

# Access samples
samples = prj.samples
```

## API Reference

### Project Class

The main class for working with PEPs:

::: peppy.Project
    options:
      docstring_style: google
      show_source: true
      show_signature: true
      merge_init_into_class: true

### Sample Class

::: peppy.Sample
    options:
      docstring_style: google
      show_source: true
      show_signature: true
      merge_init_into_class: true

### Validation and conversion

These were the separate `eido` package before version 0.50.

::: peppy.eido.validate_project
    options:
      docstring_style: google
      show_source: true
      show_signature: true

::: peppy.eido.validate_sample
    options:
      docstring_style: google
      show_source: true
      show_signature: true

::: peppy.eido.validate_config
    options:
      docstring_style: google
      show_source: true
      show_signature: true

::: peppy.eido.validate_input_files
    options:
      docstring_style: google
      show_source: true
      show_signature: true

::: peppy.eido.read_schema
    options:
      docstring_style: google
      show_source: true
      show_signature: true

::: peppy.eido.convert_project
    options:
      docstring_style: google
      show_source: true
      show_signature: true

::: peppy.eido.inspect_project
    options:
      docstring_style: google
      show_source: true
      show_signature: true

### PEPhub client

This was the separate `pephubclient` package before version 0.50.

::: peppy.pephubclient.PEPHubClient
    options:
      docstring_style: google
      show_source: true
      show_signature: true
      merge_init_into_class: true
