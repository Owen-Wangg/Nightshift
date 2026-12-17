### ns shard: a shard with no tests is not a failure

- A shard that got only files without tests (for example a fixtures file) exits 5, "no tests collected". It
  now shows `no tests` in the table and does not fail the run. The run still fails when no shard ran any test.
