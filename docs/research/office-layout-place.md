# ns office rooms: state by place

Prototype of one variant for the canvas world of `ns office`. The page chrome (header chips, attention strip, More menu,
panel, filters) is unchanged. Open it with `?demo=1&n=N` (N = 0, 1, 10, 30 ...).

Pictures: the prototype screenshots (n=0, n=1, n=10, n=30 and a panel open) were removed when the final layout was built; the final layout is described in [docs/office.md](../office.md#places-where-a-job-stands-is-its-state). Open `?demo=1&n=N` to see any size.

## The idea

The role rooms stay (CEO, boardroom, QA lab, dev floor, research nook, ops). What changes is that **where a job
stands is its state**, and furniture exists only for jobs:

| State | Place | What you see |
| --- | --- | --- |
| running | a desk in its role room | the old desk, sprite, label, interns, bubble |
| done | the **DONE shelf** on the back wall | a cardboard box with the short id; blue mark = PR or compare link |
| failed | the red **HELP DESK** corner (right) | the job stands there with its id and `exit code + reason` under it |
| blocked | in line at the **GUARD** desk by the door | up to 5 in a queue, first one nearest the desk |
| stale | a dim **NIGHT DESK** (bottom row of the dev floor) | grey, asleep, `zZ` |

A job that changes state walks to its new place (75 px/s) or jumps there under reduced motion. A new running job
walks in from the door. A job keeps its spot until its own state changes, so nobody moves because another job
arrived or finished (and not while a panel is open).

## What lives where

- **Desks** are generated: every pool (ceo 1, board 7, dev 12, research 6, qa 3, ops 4) is a list of candidate spots,
  filled in job-id order (= start order). A desk is drawn only while a running job sits at it. A full pool overflows
  to the next free desk of dev, research, ops, qa, board. No spot at all gives a "+N running, no free desk" plate.
- **DONE shelf**: two tiers of 27 boxes on the back wall (54). Boxes leave after the finished-job TTL, as before.
- **HELP DESK**: 8 spots in 2 rows, a counter with a red beacon and a "N waiting" count. The corner glows red while
  anyone waits. More than 8 gives "+N more failed".
- **GUARD**: the old lobby rug, with a guard desk and an amber lamp. More than 5 gives "+N".
- **Server racks (ops)** now carry data: 35 lights, one per job in start order, coloured by state
  (green running, amber blocked, red failed, grey stale, blue done).
- **Lighting**: a room with nobody in it is dimmed; the night row is always dim; the help desk glows red when used.
- Desk ids are the same 7 px label as before; boxes and help-desk tags use the same type.

## How it scales

- **n=0**: every room dimmed, empty shelf, "no tickets" at the help desk. Quiet, no empty furniture.
- **n=1**: one desk (or one box); the rest of the floor stays quiet.
- **n=10**: 4 desks lit in 3 rooms, 3 boxes, 1 at the help desk, 1 in line, 1 asleep. Each state is readable
  without icons.
- **n=30**: 12 running, 9 boxes, 3 waiting at the help desk, 3 in the guard line, 3 asleep. Still one screen.
- Capacity before "+N": 37 desks, 54 boxes, 8 help, 5 guard, 5 night desks.

## What changed in code

| File | Change |
| --- | --- |
| `office_static/office.js` (about +230, -120) | places section (slots, `placeOf`, claim, walk/settle), background (shelf planks, help carpet, guard desk, racks, night row), `drawBox`, two-line help tags, `drawProps` (rack lights, lamps), `drawLights`, `drawPlates`, hit test for boxes, API: `desks()` returns only used desks, `characters()` gains `place`, `home`, `seated`, `box`; new `places()` |
| `office_static/demo.js` (about +40) | `?demo=1&n=N` generator with a fixed mix (40% running, 30% done, 10% each failed, blocked, stale); no `n` keeps the 21 fixed jobs |
| `m-events.js` (-25, +12) | no longer mirrors the slot table; reads `api.characters()` (`home`, `seated`) |
| `m-clutter.js` (+10) | desk scene items are added the first time a spot is used |
| `m-bubble.js` (+4) | a bubble stays inside the room of its desk (`api.places()`) |
| `m-hover.js` (+1) | hit test for shelf boxes |
| tests | `test_office_layout.py` rewritten for the new places; `test_office_m_events.py`, `test_office_moods.py`, `test_office_static.py` adapted |

`m-boards`, `m-blueprint`, `m-phone`, `m-helpdesk` needed no change.

## Unfinished

- The stale row, help desk and guard queue are fixed in size; more jobs than spots show only a "+N" plate, and those
  jobs have no character (they are still in the attention strip, the panel and the filters).
- Events (`m-events`) draw their lamp, coffee and stop sign at the new spot of a job; in the guard line they overlap
  the queue. Moods (smile, sweat) show at desks only.
- The `?n=N` mix is fixed; a real mix is more often "mostly done and failed" (old jobs). The shelf (54) and help
  desk (8) will then be the pressure points, not the desks.
- Boxes are not draggable or groupable (for example by batch or repo); the batch strip still does that in the chrome.
- Walking goes in a straight line through desks; there are no paths.
- The tour text and `docs/office.md` still describe the old fixed rooms. Not updated in this prototype.
- Existing issue seen on the PR board at fractional scales: card text looks distorted (also on `main`).

## Risks

- **A job that fails walks across the office to the right corner.** While reading it this is a clear signal, but
  with many failures at once it is a short parade; reduced motion avoids it.
- **Old failed jobs pile up** at the help desk until the TTL (10 min). On a long-lived office the corner can be full of
  work nobody must act on. A better rule may be "failed and not yet opened".
- **Layout depends on id order.** Spots are claimed in id order, but a job that finishes frees its desk and the next
  new job takes it, so a reload can seat the same jobs differently.
- **Small type**: box labels are 5 px in a 800 px world; at 1280 px they are readable, at narrower windows less so.
- The module API is additive (`rooms()`, extra fields of `characters()`), but `desks()` now lists only used desks:
  a third-party module that expected 44 fixed desks gets fewer.
