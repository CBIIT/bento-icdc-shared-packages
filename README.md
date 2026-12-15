# ICDC shared Python packages

Independent Python distributions for reusable Bento ICDC components. Each
package has its own public import path and is built from its own manifest.

| Category | Distribution | Import | Scope |
| --- | --- | --- | --- |
| View | `icdc-ui` | `icdc_ui` | UI components and themes |
| Service | `icdc-data` | `icdc_data` | Data validation and processing |
| Service | `icdc-ml` | `icdc_ml` | Traditional ML preprocessing, training, and evaluation |
| Utility | `icdc-utils` | `icdc_utils` | General Python helpers |

The first release contains four package scaffolds. Each exports its version
and has no third-party runtime dependencies. Add reusable capabilities as the
first consumers are identified. The repository root contains tooling
configuration.

## Develop

Use Python 3.11 or later. CI currently uses Python 3.12.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
bash scripts/install-workspace.sh
python scripts/project.py test
python -m ruff check .
```

On Windows, activate with `.venv\Scripts\activate` and use
`python scripts/project.py install` for editable installs.

For a local Neo4j database restored from a dump, plus optional OpenSearch,
JBrowse reference indexing, and the frontend/backend with automatic OpenSearch loading,
see [Local development with Docker](docker/README.md). The frontend and backend
are standalone repositories included as Git submodules under `apps/`;
clone with `--recurse-submodules`, or run
`git submodule update --init --recursive` in an existing clone.

To import the local migration TSVs into Neo4j, follow [Load TSVs into local
Neo4j](docker/README.md#load-tsvs-into-local-neo4j).

## Share and update dependencies

Declare each package's direct runtime requirements in its
`packages/<name>/pyproject.toml`. Put shared compatibility constraints and CVE
remediation bounds in `security/constraints.txt`. Both the workspace installer
and CI apply that file while resolving all packages together.

See [Central Python dependencies](security/README.md) for adding a package,
handling optional extras, applying a dependency fix, and getting that fix
into a consuming service.

## Install from a public release

After the maintainer publishes the first GitHub Release, download the wheel
for the package you need from its **Assets** list. Use the wheel URL as a
direct pip requirement. This example uses the repository URL from the
package metadata. Substitute your public owner and repo if they differ.

```bash
python -m pip install 'icdc-utils @ https://github.com/CBIIT/icdc-packages/releases/download/v0.1.0/icdc_utils-0.1.0-py3-none-any.whl'
```

Use the actual wheel filename and tag from the published release. Public
release assets are the download channel for consumers. The CI artifact is
the build handoff. For a source install, use the pinned
[Git requirements example](requirements-github.example.txt).

## Release

See [Release and GitHub setup](docs/github-setup.md) for the first release,
tagging, smoke checks, and recovery. See [Package boundaries](docs/architecture.md)
for design conventions.
