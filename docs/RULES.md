# Rule catalog

Every code RollbackProof can report. If several apply, the verdict follows the order ERROR, INVALID, FAIL,
INCOMPLETE, REVIEW, PASS. The coverage flag is reported separately.

## Blocking (FAIL)

| Code | Meaning | What to check |
| --- | --- | --- |
| `CANDIDATE_CONTROL_FAILED` | The candidate fails on its own schema. | Repair the candidate or its probe. |
| `CANDIDATE_STARTUP_FAILED` | The candidate does not start, so it cannot migrate. | Start the candidate in its own environment. |
| `MIGRATION_FAILED` | The candidate migrations failed on a database that holds data. | Run the named migration on a copy that holds representative rows. |
| `NEW_CODE_OLD_SCHEMA` | The candidate fails on the schema of the previous release. | Migrate first, or make the candidate tolerate the previous schema. |
| `OLD_CODE_NEW_SCHEMA` | The previous release fails on the upgraded schema. | Check whether both releases can read and write during a staged transition. Keep the old data. |
| `ROLLBACK_AFTER_WRITE` | The previous release fails after the candidate has written rows. | If the probe also fails in cell A/B, repair that first. Otherwise make the previous release accept the new values. |

## Incomplete coverage (INCOMPLETE)

| Code | Meaning | What to check |
| --- | --- | --- |
| `ATTRIBUTION_WITHHELD` | A cell failed, but its control cells are not healthy, so the cause is unclear. | Repair the control cells, then repeat the check. |
| `BASE_CONTROL_FAILED` | The previous release fails on its own schema. | Repair the previous release, its probe or its fixture first. |
| `BASE_MIGRATION_FAILED` | The previous release cannot build its own schema from zero. | Repair the migration history of the previous release. |
| `BASE_STARTUP_FAILED` | The previous release does not start in its own environment. | Repair the environment or settings of the previous release. |
| `CELL_NOT_EXECUTED` | A mandatory cell was not executed. | Resolve the earlier finding, then repeat the check. |
| `DEPENDENCY_MISMATCH` | A release environment differs from the lock file of its commit. | Rebuild the environment from the lock file of that release. |
| `DEPENDENCY_MISSING` | A release environment lacks a required package. | Install the locked dependencies in that environment. |
| `DIRTY_INPUT` | The checkout has changes that the named commit does not contain. | Commit the changes, or name a separately staged snapshot by its commit ID or tag. |
| `ENGINE_LIMITATION` | A migration needs a privilege or extension that the isolated database lacks. | Install the extension on this host, or separate the privileged step from the release. |
| `ENGINE_UNAVAILABLE` | The selected database engine is not available. | Install the matching database binaries and name their directory in the registry. |
| `FIXTURE_FAILED` | Synthetic records could not be loaded. | Run the fixture loader against its own release. |
| `GIT_UNAVAILABLE` | No usable local Git was found. | Install Git on this host. |
| `INTERPRETER_MISSING` | A release interpreter is missing or cannot start. | Install the application environment named in the registry. |
| `INTERRUPTED` | The operator interrupted the evaluation. | Repeat the command. |
| `ISOLATION_REFUSED` | An input could reach something outside the isolated run. | Remove network addresses, database sockets and broad directories from the registry. |
| `ISOLATION_UNVERIFIED` | The isolation boundary could not be verified, so nothing was started. | Allow unprivileged user namespaces for bubblewrap on this host. |
| `MIGRATIONS_DISABLED` | The settings of a release disable migrations for an application. | Use settings that keep the real migration history. |
| `OBJECT_MISSING` | A required Git object is not available locally. | Stage a complete clone. |
| `PLAN_CHANGED` | The releases or inputs differ from the approved plan. | Review a new plan before the check. |
| `PLATFORM_UNSUPPORTED` | Releases can only be examined on Linux. | Use a prepared Linux x86-64 host. |
| `PROBE_CHANGED_SCHEMA` | A probe migrated, replaced or altered its database. | Use the supplied database and remove test-runner setup from the probe. |
| `PROBE_MEMORY_LIMIT` | A probe exceeded its memory limit. | Reduce the fixture or raise the local limit. |
| `PROBE_MISSING` | A required probe is not available. | Register the probe and stage its trusted file. |
| `PROBE_NO_ASSERTIONS` | A required probe reported no assertion. | Assert an observable result in the probe. |
| `PROBE_SKIPPED` | A required probe skipped itself. | Make the probe run unconditionally. |
| `PROBE_TIMEOUT` | A probe exceeded its time limit. | Look for a lock or an endless task in the probe. |
| `REFERENCE_UNAVAILABLE` | A release reference does not name exactly one local commit. | Stage the commit locally and use a full reference name. |
| `REGISTRY_MISSING` | The local probe registry does not exist. | Stage registry.json in the trusted directory. |
| `REPOSITORY_UNAVAILABLE` | The current directory is not a usable local repository. | Run the command from the repository root. |
| `ROLLBACK_NO_WRITES` | The candidate fixture wrote no rows for the rollback cell. | Write representative new values in the candidate fixture. |
| `RUNNER_UNAVAILABLE` | The trusted isolation runner is not available. | Install bubblewrap on this host. |
| `RUN_ACTIVE` | The run is still active. | Wait for the run to end, or interrupt it. |
| `RUN_TIMEOUT` | The run exceeded its time limit. | Select fewer probes or raise the local limit. |
| `SETTINGS_UNSUPPORTED` | The settings of a release define more than one database. | Supply settings with a single database for this check. |
| `SOURCE_UNSUPPORTED` | A release contains content that cannot be staged safely. | Remove submodules and links that leave the tree, or stage a separate snapshot. |
| `SUMMARY_LIMIT` | The result does not fit the restricted summary. | Run the command without --summary-only. |

## Advice (REVIEW)

| Code | Meaning | What to check |
| --- | --- | --- |
| `ENGINE_DIFFERS` | A release is configured for a different database engine than the one checked. | Repeat the check with the engine that the deployment uses. |
| `REFERENCE_MOVED` | A reference moved during the run. The result covers the pinned commits. | Repeat the check if the new commit is the release. |
| `RELEASES_IDENTICAL` | Both references name the same commit. | Confirm the base and candidate references. |
| `SCHEMA_GAP` | Models of one release do not fit the schema of a selected cell, outside the probes. | Check whether both releases can read and write the named tables during a staged transition. |

## Invalid input (INVALID)

| Code | Meaning | What to check |
| --- | --- | --- |
| `COMMAND_INVALID` | The command line is not valid. | Run rollbackproof --help. |
| `EVIDENCE_MISMATCH` | The evidence record does not name both releases of this run. | Supply evidence recorded for the same two commits. |
| `PROFILE_INVALID` | The profile is not valid. | Compare the profile with the documented keys and values. |
| `PROFILE_MISSING` | The named profile does not exist. | Create the profile in the trusted profile directory. |
| `REGISTRY_INVALID` | The probe registry is not valid. | Compare the registry with the documented keys and values. |
| `RUN_UNKNOWN` | No journal exists for this run ID. | Take the run ID from the interrupted runs in a full plan. |

## Infrastructure (ERROR)

| Code | Meaning | What to check |
| --- | --- | --- |
| `CLEANUP_INCOMPLETE` | Owned resources remain after the run. | Run rollbackproof clean with the reported run ID. |
| `DATABASE_FAILED` | The isolated database could not be operated. | Check the database binaries and free disk space. |
| `INTERNAL_ERROR` | An internal error prevented a reliable result. | Repeat the command and report the defect. |
| `OWNERSHIP_UNVERIFIED` | Ownership of the run resources could not be confirmed, so nothing was removed. | Inspect the run directory manually. |
| `RESULT_INVALID` | A child process ended without a trustworthy result. | Repeat the check and inspect free memory. |
| `SCHEMA_MISMATCH` | A cell did not start from the expected schema. | Repeat the check and report the defect. |
| `STATE_UNSUPPORTED` | The run journal is damaged or has an unknown version. It was not changed. | Use the version that wrote the journal, or inspect it manually. |

## Information (no effect on the verdict)

| Code | Meaning | What to check |
| --- | --- | --- |
| `CELL_NEW_CODE_NEW_SCHEMA` | Mandatory cell: candidate on the upgraded schema. | Review the selected probes. |
| `CELL_NEW_CODE_OLD_SCHEMA` | Mandatory cell: candidate on the previous schema. | Review the selected probes. |
| `CELL_OLD_CODE_NEW_SCHEMA` | Mandatory cell: previous release on the upgraded schema. | Review the selected probes. |
| `CELL_OLD_CODE_OLD_SCHEMA` | Mandatory cell: previous release on its own schema. | Review the selected probes. |
| `CELL_ROLLBACK_AFTER_WRITE` | Mandatory cell: previous release after candidate writes. | Review the selected probes. |
