### kr shard builds the snapshot once

- `kr shard` now builds, scans and uploads the working-tree snapshot once and every shard imports that same bundle, instead of each shard doing its own `git add`, secret scan, `git bundle create` and upload. A fallback to full history or files-only is also built once.
