### Office modules load automatically

- The server lists `office_static/m-*.js` and injects the script tags (with the CSP nonce) into `index.html`; a new module no longer edits the page.
- Load order comes from a first-line `// kr-order: N` comment in each module file (default 1000, then file name).
- The Chromium tests derive their module list from the files.
