# Pilot on a real project

| | |
| --- | --- |
| Project | [Healthchecks](https://github.com/healthchecks/healthchecks), an open-source monitoring service that runs in production |
| Date | 2026-12-26 |
| Size | About 190 migrations across its applications, 30 installed packages for each release |
| Releases | Eight public tags, each with the packages its own `requirements.txt` pins: Django 5.0.6, 5.1, 5.2.8, 6.0.1, 6.0.3, 6.1.2 and 6.1.4 |
| Host | Debian 12 container without a network, Python 3.12, PostgreSQL 15 |

Six probes use the project's own views and worker: receive a ping, open the dashboard, show the ping history, sign up, create a check and
mark an overdue check as down. The project itself was not changed.

## Results

Every run includes the rollback cell. The findings are the same on SQLite and PostgreSQL.

| Upgrade | Order | Verdict | What breaks |
| --- | --- | --- | --- |
| v3.4 to v3.5 | schema first | FAIL | The old release cannot **receive pings** or show the ping history: `api_ping.body` was dropped |
| v3.12 to v3.13 | schema first | FAIL | The old release cannot sign users up or create checks: two new required columns of `api_check` have no database default |
| v4.0 to v4.1 | schema first | FAIL | The old release cannot show pages to signed-in users or sign users up: `accounts_profile.team_limit` was dropped. Pings and alerts still work. |
| v4.0 to v4.1 | code first, SQLite only | FAIL | The new release cannot sign users up on the old schema. After the migration, a rollback fails as above. |
| v5.0.3 to v5.1 | schema first | PASS | Nothing in the selected probes |
| v5.0.3 to v5.1 | mixed, SQLite only | FAIL | The new release needs `accounts_profile.totp_last_timecode`, so the migration must run first |

This is not a defect of Healthchecks. Its releases are meant to be installed with a stop, and the findings apply to an upgrade while old
processes still run, or to a rollback.

**Independent check.** The four schema-first pairs were repeated on SQLite with plain Django and without RollbackProof: migrate with the new
release, then call the old one. All 24 results on the upgraded schema agree with the reports, with the same missing columns.

A check took 29 to 48 seconds with two or three checks running at the same time on 4 CPUs.

## Defects this found in RollbackProof

All are fixed. The first four have a test in the suite.

1. **A correct environment was refused.** The lock file pins `4.6` and the package calls itself `4.6.0`. Versions are now compared as pip does.
2. **Projects with the `MAILERS` setting of Django 6.1 could not start.** RollbackProof also set `EMAIL_BACKEND`, which Django then refuses.
3. **A failure did not say where it happened.** Reports now name the line of the probe and of the release, never its text.
4. **Two identical dependency findings did not name the release.** They now show the release and both versions.
5. Two explanations were misleading, for a failed control cell and for a rollback that fails because of the schema.

## Repeat it

The build needs a network, the checks do not. Build `rollbackproof-dev:3.12` first, see the [README](../README.md).

```sh
docker build -f tools/pilot/Dockerfile -t rollbackproof-pilot tools/pilot
sh tools/pilot/run.sh "v4.0 v4.1 sqlite" "v5.0.3 v5.1 postgres"
```

## Limits

One project, chosen and configured by the implementer. The rows are synthetic and few, six probes cover a small part of the application, and
Celery, several databases and PostgreSQL extensions do not occur in it.
