# External execution evidence

- `full-suite.txt`: full run on the final code: 1049 passed, 0 failed, 1 warning.
- `benchmark/results/ext-*`: the four local benchmarks on that code.
- Tests: `tests/test_autolead_external.py` (54). HTTPS servers on this computer with a
  throwaway certificate authority. The name look-up and final connection are replaced
  in tests; no real website or public address was contacted.
