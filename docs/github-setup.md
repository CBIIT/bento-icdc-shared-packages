# Release and GitHub setup

The repository URL in the package metadata is
`https://github.com/CBIIT/icdc-packages`. Before publishing, confirm the
actual repository URL and visibility and add the organization's approved
license to the repository and package distributions. This checkout does
not specify the license. When approved, include the license file and its
metadata in each independently distributed package.

## Validate the first release

1. Push the reviewed source to `main` and confirm **Validate and release
   Python packages** passes. The workflow lives in `.github/workflows/release.yml`.
2. Check that the current version is ready to ship:

   ```bash
   python scripts/project.py check --tag v0.1.0
   python scripts/project.py build --outdir release-assets
   python -m twine check --strict release-assets/*.whl release-assets/*.tar.gz
   python scripts/verify_wheels.py release-assets/*.whl
   ```

3. Tag the reviewed commit and push that tag:

   ```bash
   git tag -a v0.1.0 -m "ICDC packages 0.1.0"
   git push origin v0.1.0
   ```

The workflow checks that the tag matches the committed package versions.
After lint, build, install, tests, and audit succeed, it publishes the tested
wheels and source distributions to a GitHub Release for the existing tag.
The publish job uses its GitHub token to create the release. On a public
repository, verify that a signed-out client can download the assets and
install a wheel in a fresh environment. [GitHub release assets](https://docs.github.com/en/rest/releases/assets#get-a-release-asset).

## Subsequent releases and recovery

Set the coordinated version locally with
`python scripts/project.py set-version --version 0.1.1`. Review and commit
the version files before pushing the new tag. The workflow reads the checked-in
versions. A tag such as `v0.2.0rc1` produces a GitHub prerelease.

If validation fails, inspect the failing job and its dependency audit artifact.
Use a new tag and package version for a corrected released artifact. If a
publish attempt stops after creating a draft, inspect its assets before
retrying and publish it only after confirming they match the validated build.
