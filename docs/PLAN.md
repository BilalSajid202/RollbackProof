# Implementation plan

Source of truth: [RollbackProof-SRS.md](../RollbackProof-SRS.md) (DP-SRS 1.0).

## Shape

A standard-library-only Python package that runs on Linux. The offline bundle is therefore one wheel.

| Module | Responsibility | Requirements |
| --- | --- | --- |
| `cli`, `report`, `contract`, `catalog` | Arguments, verdict precedence, output, summary validation | section 5, DPQ-04, DPQ-05 |
| `strictjson`, `config` | Trusted profile, registry and probe files | DPQ-03 |
| `process`, `gitio` | Bounded children, hardened Git plumbing, pinned release sources | DP-01, DPQ-01, DPQ-08 |
| `environments`, `planner` | Static reading of installed packages, matrix, plan ID | DP-01, DP-02, DP-08 |
| `sandbox`, `harness` | Namespace boundary, code that runs inside it | DP-03, DP-05, DPQ-07 |
| `workspace` | Ownership marker, journal, cleanup | DP-09 |
| `engines` | SQLite and PostgreSQL states | DP-03, DP-04 |
| `execution`, `operations` | Run lifecycle, parallel probes, attribution, rollback | DP-04 to DP-08 |

## Milestones

Each one ends with a green test run on Linux, a commit and a push to `main`.

1. **Foundation**: packaging, command contract, strict configuration, result contract.
2. **Plan**: pinned releases, dependency sets, compatibility matrix, `plan`.
3. **Isolation**: sandbox with self-verification, ownership journal, `clean`.
4. **SQLite pilot**: schema states, controls, mixed cells, attribution (SRS section 9: first ship).
5. **Rollback and PostgreSQL**: post-write cell, private cluster, worker probes.
6. **Distribution**: both skills, offline bundle, operator documentation.
7. **Evidence**: Python 3.11 to 3.14, network trace, benchmark, adversarial audit, acceptance record.

## Decisions where the SRS leaves room

| Topic | Decision | Reason |
| --- | --- | --- |
| Isolation runner | bubblewrap namespaces on the host | Interpreters and database binaries are absolute host paths, and the kernel enforces the boundary |
| Verification | Code inside the sandbox compares its namespaces, mounts and capabilities with the host before any environment or project code loads | A flag on the command line proves nothing |
| Registry | `registry.json` and `probes/` beside `profiles/` | Reviewer-owned, outside both releases |
| Fixture loaders | The base loader fills the original schema. The candidate loader writes the representative rows of the rollback cell. | Gives each registry entry of section 3 one purpose |
| Listing cells in a plan | Mandatory cells are informational codes, such as `CELL_OLD_CODE_NEW_SCHEMA` | The skills must list the cells from a summary with seven fixed keys |
| Previous release fails its control | INCOMPLETE | Nothing can be concluded about the candidate |
| Candidate fails its control or its migration | FAIL | A confirmed blocking condition |
| Probe or run exceeds a limit | INCOMPLETE | DPQ-08 "record incomplete coverage when a resource limit prevents completion" |
| Moved reference | The run uses pinned commits, reports REVIEW if a name moved, and `--plan-id` ties a check to a reviewed plan | DP-01 |
| Dirty checkout | Refused when a release is named by `HEAD` or a branch. A tag, commit ID or other full reference is a separately identified snapshot. | DP-01 |
| Untested tables | The models of each release are compared with the schema they would meet. A gap no probe caught is REVIEW. | Section 4 recommends checking renames, and a pass must not hide them |
| Settings for another engine | REVIEW | Section 1: SQLite results cannot certify PostgreSQL |
| ProofRun evidence | `evidence/<ID>.json` names the two commits. A mismatch is INVALID. | Section 8: verify both releases before display |
