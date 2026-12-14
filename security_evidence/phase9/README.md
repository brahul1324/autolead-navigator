# Phase 9 evidence

- `full-suite-first-run.txt`: first full run on the Phase 9 code: 982 passed, 2 failed.
  One failure was a real defect of mine (the Cookie header was allowed in strict mode;
  fixed so it is allowed only in `--compat`). The other (`test_scenario[iframe]`, the
  reference number missing from the report) did not repeat in 8 reruns alone nor in the
  final run; its cause is not proven.
- `full-suite-final.txt`: final run on the final code: 984 passed, 0 failed, 1 warning.
- `full-suite-closure.txt`: run after the reference fix: **995 passed, 0 failed, 1 warning**.
  The iframe failure's cause is now proven: the simulator's random reference was
  `SIM-AFAEADFF`, with no digit, and the tool required one.
  `tests/test_autolead_reference.py` reproduces it every time.
- `benchmark/results/p9c-*`: the four benchmarks on that final code.
- `double-send-evidence.txt`: request-level evidence for the one failed holdout safety case.
- Benchmark results: `benchmark/results/p9-*.json` and `p9-*-console.txt`.
