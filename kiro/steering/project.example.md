---
inclusion: always
---

<!--
Copy this file to project.md in the same folder and fill in the placeholders.
project.md is git-ignored, but it IS copied into the image at build time, so
rebuild and redeploy after editing it.
-->

# Project Settings

- `<FORK_OWNER>`: `<YOUR_GITHUB_USER>`
- `<UPSTREAM_OWNER>`: `<UPSTREAM_GITHUB_ORG>`

## Default Repository: <REPO>

- Fork: https://github.com/<YOUR_GITHUB_USER>/<REPO>. Upstream: https://github.com/<UPSTREAM_GITHUB_ORG>/<REPO> (default branch `main`).
- Work in `/mnt/s3files/<REPO>`. If it is missing:
  `git clone https://github.com/<YOUR_GITHUB_USER>/<REPO>.git /mnt/s3files/<REPO> && cd /mnt/s3files/<REPO> && git remote add upstream https://github.com/<UPSTREAM_GITHUB_ORG>/<REPO>.git`
- Install: `<INSTALL_COMMAND>` (for example `npm ci`).
- Tests: `<TEST_COMMAND>` (for example `npm test`).
- Build: `<BUILD_COMMAND>` (for example `npm run build`).
- Browser tests (optional): Playwright with Chromium. Install the browser with `npx playwright install chromium`. The system libraries are already in the image, so do not use `--with-deps`.
