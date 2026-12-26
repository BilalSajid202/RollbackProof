# Release a version

Publishing a GitHub release starts `.github/workflows/publish.yml`. It runs all tests, uploads the wheel to PyPI and attaches the offline
bundle to the release. A version on PyPI can be withdrawn but never replaced.

**Once, by the owner**

The repository still has its old name, DeployProof. If you rename it, do so first and use the new name in step 2. GitHub redirects old links.

1. Create a PyPI account with two-factor authentication.
2. Under *Publishing*, add a pending publisher for GitHub: project `rollbackproof`, owner `BilalSajid202`, repository `RollbackProof`, workflow
   `publish.yml`, environment `pypi`.
3. In the GitHub repository, open *Settings, Environments*, create `pypi` and add yourself as required reviewer. PyPI then receives nothing
   until you approve it.

**For each version**

1. Set `__version__` in `src/rollbackproof/__init__.py`, push, and wait until the tests pass.
2. Create a GitHub release with the tag `v` plus that version, for example `v1.0.0rc1`. Mark versions with letters as pre-release. The
   workflow refuses a tag or mark that does not match.
3. Approve the `pypi` step.
