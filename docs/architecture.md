# Package boundaries

- **View** contains presentation components and the interaction logic they
  need. Put UI framework dependencies in `icdc-ui` when a feature needs one.
- **Service** contains reusable domain-agnostic processing and integrations.
  Keep data validation and transformation in `icdc-data`. Keep traditional
  model preprocessing, training, and evaluation in `icdc-ml`.
- **Utility** contains small helpers without dependencies on View or Service
  packages.

Use explicit public exports in each package's `__init__.py`, typed inputs,
and small synthetic examples. Keep application-specific authentication,
API URLs, and cohort behavior in consuming applications. Document how
consumers obtain any sibling dependency distributed only on GitHub.

Shared dependency versions are managed in
[the central constraints guide](../security/README.md).
