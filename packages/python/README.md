# Python packages

The backend (`app/`), the worker (`worker/`), the shared library (`analytiq_data/`), the developer
commands (`devtasks/`) and the Python SDK (`sdk/`).

Dependencies are declared in the repository's `pyproject.toml` and locked in `uv.lock`. `uv run` (any
command) installs them into `.venv` at the repository root; the backend image installs the same
versions (`deploy/shared/docker/Dockerfile`).

```bash
uv add 'somepackage>=1.2'          # add a dependency (updates pyproject.toml and uv.lock)
uv add --dev 'somepackage>=1.2'    # a test or development dependency
uv lock --upgrade-package litellm  # upgrade one package within its range
uv lock --upgrade                  # upgrade everything (then run uv run tests)
```

Commit `pyproject.toml` and `uv.lock` together.
