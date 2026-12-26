# Operator guide

RollbackProof answers one question about two Django releases: can the previous release keep serving requests after the migration, and can
the team roll back after new writes? Only exit 0 for the exact operation and scope you asked for counts as success.

## 1. Prepare the host

The host is Linux x86-64 with these programs already installed:

| Program | Purpose |
| --- | --- |
| CPython 3.11 to 3.14 | Runs RollbackProof |
| Git | Reads the two releases |
| bubblewrap (`/usr/bin/bwrap`) | Isolates application code. Unprivileged user namespaces must be allowed. |
| PostgreSQL 13 or later: `postgres`, `initdb`, `psql` | Only for `"engine": "postgres"` |
| One Python environment for each release | Contains Django and the locked dependencies of that release |

Some distributions, among them Ubuntu 24.04, block unprivileged user namespaces with AppArmor. `plan` then reports
`ISOLATION_UNVERIFIED`. Allow them for bubblewrap with the supplied [profile](apparmor-bwrap), which section 2 shows how to get. This lets every local user run bubblewrap
with user namespaces, so ask the administrator of a shared host first. RollbackProof has no switch that skips isolation.

```sh
sudo cp docs/apparmor-bwrap /etc/apparmor.d/bwrap
sudo apparmor_parser -r /etc/apparmor.d/bwrap
```

## 2. Install

Use a new virtual environment, not one of the application environments.

**From PyPI.** `--pre` accepts a release candidate:

```sh
python3 -m venv ~/rollbackproof
~/rollbackproof/bin/pip install --pre rollbackproof
~/rollbackproof/bin/rollbackproof --version
```

The later sections write only `rollbackproof`. Activate the environment first with `. ~/rollbackproof/bin/activate`, or use the full path.

The package contains only the program. Get the examples, the AppArmor profile and the skills from the repository. Run the
commands of this guide that name `docs/`, `examples/` or `skills/` in that directory. The repository calls the last one `integrations/`.

```sh
git clone --depth 1 https://github.com/BilalSajid202/RollbackProof.git
cd RollbackProof
```

**From the offline bundle.** Download it from the [releases](https://github.com/BilalSajid202/RollbackProof/releases), move it to the machine
and unpack it. Compare `release/SHA256SUMS` with a trusted copy, then install into a new virtual environment from the bundle directory:

```sh
sha256sum --check --quiet release/SHA256SUMS
python3 -m venv /opt/rollbackproof-1.0.0rc2
/opt/rollbackproof-1.0.0rc2/bin/python -m pip --isolated install --no-index --find-links ./wheelhouse --require-hashes -r ./release/requirements.lock
/opt/rollbackproof-1.0.0rc2/bin/rollbackproof --version
```

For an upgrade, create another environment and keep the old one until the new one is accepted. Finish or clean interrupted runs first.

An administrator can fix the trusted directory for all users of an environment. Write
`<environment>/etc/rollbackproof/site.json` with `{"config_directory": "/etc/rollbackproof"}`.

## 3. Trusted configuration

The default directory is `~/.config/rollbackproof` (or `$XDG_CONFIG_HOME/rollbackproof`). It must lie outside the examined repository.
Files must belong to you or root, must not be writable by everyone and must not be links. Start from the examples and change every path and name in them:

```sh
mkdir -p ~/.config/rollbackproof
cp -r examples/profiles examples/probes examples/registry.json ~/.config/rollbackproof/
chmod -R go-w ~/.config/rollbackproof
```

```text
profiles/rollout.json    what to check
registry.json            how each release runs each probe
probes/*.py              probe and fixture functions
evidence/<ID>.json       optional ProofRun association
```

**Profile.** All six keys are required: `base`, `candidate`, `engine` (`sqlite`, `postgres`), `strategy` (`schema_first`, `code_first`,
`mixed`), `rollback` and `probes`.

**Registry.** `schema_version` is 1. `runner` defaults to `/usr/bin/bwrap`. `postgres` names the directory of the database binaries.
`limits` is optional: `probe_seconds` (60), `run_seconds` (900), `memory_mb` (4096) and `parallel_probes` (4). Each probe ID has a `base`
and a `candidate` entry:

| Key | Meaning |
| --- | --- |
| `interpreter` | Absolute path of the Python executable of that release |
| `settings` | Settings module inside the release |
| `fixture` | `module:function` in `probes/`. For `base` it loads the synthetic rows. For `candidate` it writes the rows of the rollback cell. |
| `probe` | `module:function` in `probes/` |
| `arguments` | Strings available as `probe.arguments` |
| `source_root` | Optional directory in the repository that holds the importable packages, default `.` |
| `lock` | Optional lock file in the commit. Accepted formats: pinned requirements, `uv.lock`, `poetry.lock`, `pdm.lock`, `pylock.toml`, `Pipfile.lock`. Installed versions must match it. |
| `environment` | Optional synthetic variables that the settings need |

All selected probes must agree on the interpreter, settings, source root, lock and environment of a release. Network addresses and
database sockets are refused. If the settings insist on a URL, use a host that ends in `.invalid`.

**Probes.** A probe receives one object. `probe.check(condition)` and `probe.equal(a, b)` count as assertions. A plain `assert` can fail a
probe but does not count, so a probe without a counted assertion is incomplete. Each probe gets its own copy of the database.

- Assert on rows your fixture created. The rollback cell adds rows, so do not assert exact totals.
- Let the candidate fixture write **every new value** the candidate can store, such as a new status. The rollback result only covers those.
- If a control cell fails, start with the lines the finding names. Often a setting is missing, such as `EMAIL_HOST`: add a synthetic value
  to `environment`.
- Call worker tasks as functions. Celery and Django tasks run in the same process.

RollbackProof imports your settings and replaces `DATABASES`, caches, email, logging, `MEDIA_ROOT` and task backends. The rest is unchanged.

## 4. Check a release

```sh
rollbackproof plan --profile rollout
rollbackproof check --profile rollout
```

`plan` runs no project code and creates nothing. It lists the mandatory cells, the omitted cells and every missing prerequisite. In JSON
output, mandatory cells appear as informational codes that start with `CELL_`. A passing plan says nothing about compatibility.

To make sure that `check` runs exactly what you reviewed, pass the `plan_id` of the full plan with `check --plan-id ID`.

| Exit | Verdict | Next step |
| --- | --- | --- |
| 0 | PASS | The selected strategy passed for the selected probes. Read the omitted cells: they are untested. |
| 1 | FAIL | Read each finding. Check the coverage flag too. |
| 2 | INVALID | Correct the command or configuration. |
| 3 | INCOMPLETE | Something required did not run. Not a pass. |
| 4 | ERROR | The infrastructure failed. Repeat after the cause is fixed. |
| 5 | REVIEW | Everything ran. A person must judge the advice. |
| 130 | interrupted | The evaluation is void. |

[RULES.md](RULES.md) explains every code. `--format json --summary-only` prints the restricted summary for automation. If it reports
`SUMMARY_LIMIT`, run the command again without `--summary-only`.

`check --evidence ID` shows a ProofRun evidence ID in the report if `evidence/ID.json` names the same two commit IDs.

## 5. Recover an interrupted run

RollbackProof removes its processes, databases and files on success, on errors and on Ctrl+C. If it was killed or the host stopped, a
journal stays in `~/.local/state/rollbackproof/runs`.

1. Run `rollbackproof plan --profile rollout`. The scope lists `interrupted_runs`.
2. Review the directory named in `<run ID>.json`.
3. Run `rollbackproof clean --run RUN_ID`.

`clean` checks the journal, the ownership marker, the directory identity and the lock again. If anything does not match, it reports
`OWNERSHIP_UNVERIFIED` or `STATE_UNSUPPORTED` and removes nothing. Inspect the directory yourself in that case.

## 6. Skills

Copy a skill into a trusted repository yourself. Do not overwrite an existing one:

```sh
cp -rn skills/claude-code/.claude /path/to/repository/
cp -rn skills/codex/.agents /path/to/repository/
```

Both skills run the same `plan` command and never more than that. RollbackProof does not need either host.

## 7. Known limits

- The result covers the selected probes, rows, strategy and engine only. It does not predict lock duration or load.
- SQLite results say nothing about PostgreSQL. Settings that use another engine than the profile are reported as `ENGINE_DIFFERS`.
- One database per project. Projects with several aliases are reported as `SETTINGS_UNSUPPORTED`.
- The application role is not a superuser, so migrations can only create trusted PostgreSQL extensions. PostGIS and other custom database
  backends are replaced by the standard backend.
- The PostgreSQL cluster uses the C locale and UTF-8.
- Submodules and links that leave the tree are refused. Git LFS files are staged as their pointer files.
- Probe files are trusted. The sandbox protects the host from application code, not the result from a probe written to deceive.
