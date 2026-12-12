### kr shard: shards with four or more Chromium files run

- `kr shard` jobs set `KR_ALLOW_ALL_BROWSER=1`. A shard is already the split that the Chromium all-file
  refusal asks for, but a shard that got four or more browser files was refused, and under pytest-xdist
  that showed only as "Unexpectedly no active workers available".
