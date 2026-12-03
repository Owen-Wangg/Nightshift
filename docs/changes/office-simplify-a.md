### kr office: simpler page (stage A)

- Removed 18 office modules: weather, celebrate, walk, share, mailroom, fame, lounge, archive, elevator, replay, wall, tour, terminal, compare, servers, warroom, guardwall and ambience. Their unit and browser tests, demo data and user guide bullets are gone too. `#off=weather` and other old flags are ignored.
- The annex is gone: the office is the whole world (800 by 390 logical pixels). Modules draw only inside it.
- New `settings` button in the header: a high contrast look and one switch per optional module (accountant, daily report, flow blueprint, failure triage board). No day and night light, sound, seasons or party mode any more.
- The accountant is opt-in and off by default; it opens as a dialog from the settings. The help desk is now one chip in the header (`ALL OK`, or the worst problem with its fix).
- The cat and two plants are static props in the office (the cat sleeps by the busiest running desk). The failure triage board now lists the distinct guard block messages in its guard group.
