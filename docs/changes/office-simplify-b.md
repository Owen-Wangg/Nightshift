### ns office: a first screen that answers "what needs me"

- The header is one line: developer, job counts by state (running, blocked, failed, done), updated Ns ago, the health chip, a `?` legend button and a More menu. A click on a count sets the state filter. One function counts the loaded jobs and the header, the tab title and the task board all use it, so they no longer disagree; the board says `loaded`.
- The timeline, notify, load older jobs, report and settings buttons moved into one More menu (keyboard and Escape work). The repo and batch filters show only when there is more than one repo or batch.
- The per-role median and longest line is gone. The session line shows only a problem (session near 8 h, a late heartbeat); the idle-but-billed hint is unchanged.
- New attention strip above the office, only while a job is failed or blocked: one line per job with its reason, failed first, at most 5 and `+N more`.
- The job panel now reads: summary title, state with why and what to do, branch with an open link, run time and tests, copy row, log. Role, mode, exit code, heartbeat, tools and the rest are in a collapsed details section; the 16 KB log caveat is said once.
- The office canvas uses the freed height, and desk ids are drawn larger. A `?` button replaces the tour with a four line legend.
