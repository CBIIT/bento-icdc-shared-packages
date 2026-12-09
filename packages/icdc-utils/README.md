# icdc-utils

General-purpose Python utilities.

This initial package provides the packaging foundation only. Feature implementations
will be added with their own tests and examples; no application logic is migrated yet.
There are no runtime dependencies in this scaffold.

## Development

From the repository root:

```bash
python -m pip install -e packages/icdc-utils
python -m pytest packages/icdc-utils/tests --import-mode=importlib
```

## Consumer installation

Once `v0.1.0` is published in GitHub:

```bash
python -m pip install "icdc-utils @ git+https://github.com/CBIIT/icdc-packages.git@v0.1.0#subdirectory=packages/icdc-utils"
```

```python
import icdc_utils

print(icdc_utils.__version__)
```
