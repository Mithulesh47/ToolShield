# Assignment Reproducibility Demonstration (Task 14.6)

## What it proves

Once an experiment's assignment has been resolved and persisted, changing the
live Flagsmith flag does **not** alter that experiment's assignment, effective
strategy, or reproducibility. A second experiment created after the flag change
receives the new live assignment.

The demo therefore proves assignment snapshot reproducibility and isolation of
an existing experiment from subsequent flag changes.

## What it does not prove

- It does not prove all gateway security properties.
- It does not demonstrate that one enforcement strategy is universally
  superior.
- It does not exercise the real Flagsmith SDK or network; it uses a
  deterministic in-memory mock provider.

## Concepts distinguished

- **Live flag state**: the current value of the provider flag. New experiments
  resolve against this.
- **Persisted experiment assignment**: the `FlagAssignment` snapshot stored with
  an experiment at resolution time. Immutable for that experiment.
- **Effective execution strategy**: the strategy actually executed, derived from
  the persisted assignment (single strategy for `FLAGSMITH_ASSIGNED` mode).

These three are distinct and must not be conflated.

## How to run

```bash
python -m backend.app.demos.assignment_reproducibility
```

Run from the repository root with the virtual environment activated. No network,
credentials, or external services are required. The demo uses a temporary SQLite
database and cleans up after itself.

## Automated tests

```bash
python -m pytest backend/tests/services/test_assignment_reproducibility.py -q
```

## Expected output

The demo prints a phased report (A–E) ending in a final comparison showing
Experiment 1 retaining `permission_only` while Experiment 2 resolves to
`adaptive_guard` under the changed live flag, with zero resolver calls during
retrieval/export/reconciliation of Experiment 1.