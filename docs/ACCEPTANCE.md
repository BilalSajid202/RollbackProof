# Acceptance record

The product was called DeployProof until 2026-12-26. It was renamed because another project uses that name on PyPI. Commits named below may
predate the change.

| | |
| --- | --- |
| Candidate | RollbackProof 1.0.0rc1, commit `6a23a49`. Version 1.0.0rc2 has the same program code and adds installation steps to the documents. |
| Date | 2026-12-26 |
| Recorded by | The implementer (Claude Code). **No independent reviewer has signed this record.** |
| Environment | Debian 12 containers without a network, x86-64, bubblewrap 0.12.0, PostgreSQL 15, Django 4.2 (previous release) and 5.2 (candidate). Also Ubuntu 24.04 without a container on a GitHub runner, with bubblewrap 0.9.0, PostgreSQL 16, Python 3.12 and the supplied AppArmor profile. |
| Automated result | 281 passed, none skipped, on each of Python 3.11, 3.12, 3.13 and 3.14, and on Ubuntu without a container |

**1.0 is not accepted yet.** The open items are listed at the end.

## Functional requirements

| ID | Fixture | Expected | Observed | Evidence |
| --- | --- | --- | --- | --- |
| DP-01 | HEAD moved after planning and during a run, six kinds of local change, wrong lock file | Changed plan or pinned commits, dirty input refused | Pass | `test_plan.py`, `test_check.py::test_plan_id_and_moved_references`, `::test_reference_moved_during_the_run` |
| DP-02 | Every strategy with and without rollback, project with filters, hooks and start-up side effects | Matrix equals the table, nothing runs or is created | Pass | `test_plan.py::test_matrix_matches_the_table`, `::test_plan_has_no_side_effects` |
| DP-03 | Production URL, shared socket, missing or weakened isolation (11 variants), fake runners | Refusal before any application process | Pass | `test_contract.py`, `test_isolation.py` |
| DP-04 | Populated table with a failing data migration | Migration failure, separate from probes, control still runs | Pass on both engines | `test_check.py::test_failing_data_migration_on_a_populated_table` |
| DP-05 | Old reader of a renamed column, probes that migrate, rebuild or replace the database | Old/new failure with a passing control, replacement detected | Pass | `test_check.py::test_old_reader_of_a_renamed_column`, `::test_misbehaving_probes_never_pass` |
| DP-06 | New status value that the old worker rejects | Clean cell passes, rollback fails | Pass on both engines | `test_check.py::test_rollback_failure_is_not_hidden_by_a_clean_fixture` |
| DP-07 | Broken base fixture, failing controls | Attribution withheld, no pass | Pass | `test_check.py::test_broken_base_fixture_withholds_attribution`, `::test_failed_controls_withhold_attribution` |
| DP-08 | Missing worker, disabled rollback, absent engine | Incomplete, reported as untested | Pass | `test_check.py::test_missing_worker_is_incomplete_but_others_run`, `::test_disabled_rollback_is_reported_as_untested` |
| DP-09 | Run killed halfway through a migration, damaged journals and markers | Neighboring database and checkout untouched, nothing unverified removed | Pass | `test_isolation.py` (recovery) |

## Cross-cutting requirements

| ID | Fixture | Expected | Observed | Evidence |
| --- | --- | --- | --- | --- |
| DPQ-01 | Complete checks traced with all descendants, all tests without a network | Zero external attempts | Pass. Two control attempts were counted, the checks made none. | `tools/network_check.py` |
| DPQ-02 | Bundle installed without an index into a new environment | Both workflows work, a tampered wheel is refused | Pass | `test_distribution.py` |
| DPQ-03 | Malformed JSON, links, remote paths, shell characters | Controlled rejection without effects | Pass | `test_contract.py` |
| DPQ-04 | Every verdict, combined findings, damaged output, closed streams | Text, JSON and exit agree, damaged output never counts | Pass | `test_contract.py` |
| DPQ-05 | Secret markers and control characters in settings, rows and errors | No disclosure, no terminal sequences | Pass | `test_contract.py`, `test_check.py` |
| DPQ-06 | Both skills against a stub runner | Same command and decision | Pass with the stub. **Live hosts pending.** | `test_distribution.py` |
| DPQ-07 | Start-up side effect, each part of the boundary removed | Nothing runs, execution refused | Pass | `test_plan.py`, `test_isolation.py` |
| DPQ-08 | Reference fixture, exceeded time and memory limits | Budgets met, clean-up, no pass | Pass on a machine with less memory than specified | [Benchmark record](BENCHMARK.md) of commit `b47e275`, `test_check.py::test_run_limit` |

## Audit after implementation

Five defects were found by looking for ways a run could mislead, and fixed with a test for each:

- Code first with rollback did not advise on columns that no probe touched.
- A migration that needs a superuser or a missing extension was reported as a failure of the release.
- A nullable column that became required was not reported.
- Long reference lists were cut without saying so.
- One documented code could never occur.

A [pilot on a real project](PILOT.md) then found five more, also fixed.

## Open before 1.0

| Item | Why it is open |
| --- | --- |
| Independent review of blocking findings, isolation and limits | Needs a person other than the implementer |
| Live acceptance in Claude Code and Codex | Not run. The skill files and the decision rule are tested with a stub. |
| Reference benchmark with 16 GiB | No such machine was available |
| Other hosts | Only Debian 12 in containers and a virtual Ubuntu 24.04 machine were tested. Other distributions and PostgreSQL versions other than 15 and 16 were not. |
| Pilot by another team | The [pilot](PILOT.md) covers one open-source project, configured by the implementer |
