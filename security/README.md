# Central Python dependencies

Use one policy to resolve and scan dependencies across the repository. Each
distribution remains installable on its own.

| File | Responsibility |
| --- | --- |
| `packages/<name>/pyproject.toml` | Direct runtime requirements, Python compatibility, and optional extras for that package. |
| `security/constraints.txt` | Shared version bounds and security pins used by the workspace installer and CI. |
| `security/audit-extras.txt` | Supported runtime extras included in the combined audit. |
| `requirements-dev.txt` | Development, build, and audit tooling. |
| `resolved-dependencies.txt` | The exact audited third-party versions, generated as part of the CI artifact. |

## Add a dependency or a package

1. Add a direct dependency to the manifest of the package that imports it.
   Keep optional integrations in that package's `[project.optional-dependencies]`.
2. If the package exposes an optional runtime feature for consumers, add its
   `distribution[extra]` to `security/audit-extras.txt`.
3. Run `bash scripts/install-workspace.sh` and
   `python scripts/project.py test`. Package discovery is automatic for
   `packages/<name>/pyproject.toml`. Each package follows the existing
   distribution-name, module-name, and version conventions.

A shared constraint narrows the versions pip can select for a dependency
already required by at least one package. Add one when a security fix or
cross-package compatibility needs it. Keep the rationale and advisory ID
beside the constraint. The initial package scaffolds need no runtime pins.
[Python pip constraints](https://pip.pypa.io/en/stable/user_guide/#constraints-files).

## Resolve a CVE

1. Download the `python-dependency-audit` workflow artifact. Use the inventory
   to identify the affected version and the package requirements that brought
   it in.
2. Set a tested minimum or pin in `security/constraints.txt`, then rerun
   `bash scripts/install-workspace.sh --upgrade` in a virtual environment.
   If a package's range excludes the fix, update that manifest in the same PR.
3. Review the new audit result and rerun the affected tests. If an independently
   installed wheel must enforce the fix, raise the minimum in that wheel's
   package manifest and publish a new version. Services must update their
   locks or constraints and redeploy to receive the fix.

CI installs the built wheels together under the shared constraints, checks
that their requirements resolve, tests the installed packages, and scans the
exact third-party versions. It runs on PRs, weekly on the default branch, and
before publishing a tag. A failed scan blocks the release. The current audit
covers runtime dependencies on Linux and Python 3.12, including configured
extras. Build tools, test dependencies, other interpreter/platform resolutions,
and separately deployed applications have their own dependency inventories.
[PyPA pip-audit](https://github.com/pypa/pip-audit).
