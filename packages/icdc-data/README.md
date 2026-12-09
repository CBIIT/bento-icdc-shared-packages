# icdc-data

Reusable data validation and processing.

This initial package provides the packaging foundation only. Feature implementations
will be added with their own tests and examples; no application logic is migrated yet.
There are no runtime dependencies in this scaffold.

## Development

From the repository root:

```bash
python -m pip install -e packages/icdc-data
python -m pytest packages/icdc-data/tests --import-mode=importlib
```

## Consumer installation

Once `v0.1.0` is published in GitHub:

```bash
python -m pip install "icdc-data @ git+https://github.com/CBIIT/icdc-packages.git@v0.1.0#subdirectory=packages/icdc-data"
```

```python
import icdc_data

print(icdc_data.__version__)
```
