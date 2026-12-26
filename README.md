# RollbackProof

Can the previous release keep serving requests after this migration, and can the team roll back after new writes?

A column rename passes every test of the new release, yet the old processes that are still running query a column that no longer exists.
RollbackProof finds this before the deployment. It runs both Django releases against the old and the upgraded schema in an isolated local
database and reports which combination fails.

```text
$ rollbackproof check --profile rollout
RollbackProof check: FAIL
Coverage complete: yes
Findings: 1

OLD_CODE_NEW_SCHEMA (block): cell A/B, probe customer_read, phase probe, reason SCHEMA_OBJECT_MISSING
  The previous release fails on the upgraded schema.
  See: column shop_customer.full_name is missing
```

| Code | Schema | Checked | A failure means |
| --- | --- | --- | --- |
| Old | Old | Always | The previous release or its fixture is unhealthy |
| New | New | Always | The candidate fails its own contract |
| Old | New | Schema first, mixed | Old processes may fail after the migration |
| New | Old | Code first, mixed | New processes may fail before the migration |
| Old | New, after new writes | Rollback enabled | Old processes may reject newly written data |

It works offline, has no Python dependencies, never touches your checkout or an existing database, and refuses to start application code
unless the isolation is verified. Only exit 0 means the requested operation passed.

## Install

You need Linux x86-64 with CPython 3.11 to 3.14, Git, bubblewrap, one Python environment for each release, and PostgreSQL 13 or later if
you check with PostgreSQL. The [operator guide](https://github.com/BilalSajid202/RollbackProof/blob/main/docs/OPERATIONS.md) covers installation, configuration, probes and recovery.

On Ubuntu 24.04, Debian 12 or later:

```sh
sudo apt install python3-venv git bubblewrap postgresql
python3 -m venv ~/rollbackproof
~/rollbackproof/bin/pip install --pre rollbackproof
~/rollbackproof/bin/rollbackproof --version
```

`--pre` accepts a release candidate, which this is. Version 1.0 waits for an independent review, see the open items in the acceptance record.
For a machine without internet access, use the offline bundle of a [release](https://github.com/BilalSajid202/RollbackProof/releases).
Ubuntu 24.04 blocks the sandbox until you add the profile from the first section of the operator guide.

## Use it

Describe your project as in the operator guide, then run these commands inside its repository:

```sh
. ~/rollbackproof/bin/activate
rollbackproof plan --profile rollout     # matrix and prerequisites; runs no project code
rollbackproof check --profile rollout    # the real run
rollbackproof clean --run RUN_ID         # only after a crash
```

More: [rule catalog](https://github.com/BilalSajid202/RollbackProof/blob/main/docs/RULES.md), [acceptance record](https://github.com/BilalSajid202/RollbackProof/blob/main/docs/ACCEPTANCE.md), [benchmark](https://github.com/BilalSajid202/RollbackProof/blob/main/docs/BENCHMARK.md), [pilot on a real project](https://github.com/BilalSajid202/RollbackProof/blob/main/docs/PILOT.md), [specification](https://github.com/BilalSajid202/RollbackProof/blob/main/RollbackProof-SRS.md), [implementation plan](https://github.com/BilalSajid202/RollbackProof/blob/main/docs/PLAN.md).

## Develop

The tests need Docker, because they run on Linux with two Django environments and PostgreSQL:

```sh
docker build -f tools/test.Dockerfile --build-arg PYTHON_VERSION=3.12 -t rollbackproof-dev:3.12 tools
sh tools/test.sh 3.12
python tools/build_bundle.py    # offline bundle in dist/
```

On a disposable Ubuntu or Debian machine, `sh tools/test_native.sh` installs what the tests need and runs them without a container.
Maintainers publish versions as described in [Release a version](https://github.com/BilalSajid202/RollbackProof/blob/main/docs/RELEASING.md).

## License

[MIT](https://github.com/BilalSajid202/RollbackProof/blob/main/LICENSE)
