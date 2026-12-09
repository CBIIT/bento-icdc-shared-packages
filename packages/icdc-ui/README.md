# icdc-ui

Reusable UI components and themes.

This initial package provides the packaging foundation only. Feature implementations
will be added with their own tests and examples; no application logic is migrated yet.
There are no runtime dependencies in this scaffold.

## Development

From the repository root:

```bash
python -m pip install -e packages/icdc-ui
python -m pytest packages/icdc-ui/tests --import-mode=importlib
```

## Consumer installation

Once `v0.1.0` is published in GitHub:

```bash
python -m pip install "icdc-ui @ git+https://github.com/CBIIT/icdc-packages.git@v0.1.0#subdirectory=packages/icdc-ui"
```

```python
import icdc_ui

print(icdc_ui.__version__)
```
