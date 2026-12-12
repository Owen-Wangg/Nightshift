### Faster VM log follow and fetch (kr-remote)
- `logs --follow` polls the log every 0.1 s (job state about every 0.5 s); the kill grace is read at call time; `fetch` archives use gzip level 1.
