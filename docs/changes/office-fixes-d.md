### ns office: bug fixes (stage D)

- A page opened or reloaded with `#view=timeline` in the address boots again (it threw a ReferenceError before).
- The attention strip lists stale jobs after failed and blocked, and the tab title counts them. `+N more` names the kinds (`+4 more: 1 failed, 3 blocked`), shows every job that needs a look, and a second click clears it.
- With the API down, the strip and the count chips dim with the rest and the help desk chip says OFFLINE.
- Under 700 px the strip rows use two lines (3 rows at most); the `?` legend hangs under the header and has a close button.
- High contrast covers the strip, menu, legend, banner, chip and count chips.
- An edited address hash applies at once. One-key shortcuts stay quiet while the More menu or the legend has focus, and Escape with only the legend open no longer moves focus.
- The server ends a summary cut at 120 characters with an ellipsis. Demo job ids have the real shape, so `#job=` survives a reload in demo mode.
