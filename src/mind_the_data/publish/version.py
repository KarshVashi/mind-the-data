"""The published schema version, kept free of third-party imports.

Runtime scripts that only need the version (for example the ops-daily workflow,
which runs without the dev dependency group) must not import it via `schemas`,
which pulls in jsonschema.
"""

# Minor bump for an additive change (a new file or field), major for a breaking one.
SCHEMA_VERSION = "0.10.0"
