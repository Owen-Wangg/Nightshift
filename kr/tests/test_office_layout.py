"""Layout rules of the places of the office page: where a job stands says what state it is in."""

from __future__ import annotations

import itertools
import re
from importlib import resources

PAGE = resources.files("kiro_remote").joinpath("office_static", "office.js").read_text(encoding="utf-8")


def numbers(pattern: str) -> list[int]:
    match = re.search(pattern, PAGE)
    assert match, pattern
    return [int(n) for n in re.findall(r"\d+", match.group(1))]


def test_every_state_has_its_own_place():
    for line in ("k === 'done' ? 'shelf'", "k === 'failed' ? 'help'", "k === 'blocked' ? 'guard'", "k === 'stale' ? 'stale'"):
        assert line in PAGE, line
    assert "a desk exists only while a job sits at it" in PAGE  # no empty furniture: desks are drawn for occupied spots only
    assert "if (s.desk && s.occ) add(" in PAGE


def slots(pool: str) -> list[tuple[int, int]]:
    """Every (x, y) spot of a pool: the rows and columns the page generates with forEach."""
    match = re.search(r"\[([\d, ]+)\]\.forEach\(y => \[([\d, ]+)\]\.forEach\(x => addSlot\('" + pool + "'", PAGE)
    assert match, pool
    ys, xs = ([int(n) for n in group.split(",")] for group in match.groups())
    return [(x, y) for y in ys for x in xs]


def test_the_guard_queue_does_not_run_into_the_door_and_its_people_are_apart():
    spots = slots("guard")
    ys = sorted({y for _x, y in spots})
    xs = sorted({x for x, _y in spots})
    assert len(spots) >= 6 and min(b - a for a, b in itertools.pairwise(ys)) >= 22  # a character is about 29 px high; in a line they overlap a little, never fully
    assert ys[-1] + 5 < 386  # the feet end above the wall under the door
    assert min(b - a for a, b in itertools.pairwise(xs)) >= 50  # the id stands to the right of each head: 9 + 33 px, then the next column
    assert xs[-1] + 9 + 34 <= 584  # the last plate (badge and a 4 digit id, 33 px) ends inside the rug, left of the wall


def test_the_help_desk_plates_do_not_overlap_and_stay_inside_the_wall():
    spots = slots("help")
    ys = sorted({y for _x, y in spots})
    xs = sorted({x for x, _y in spots})
    assert min(b - a for a, b in itertools.pairwise(xs)) >= 62  # a plate and its reason stand right of the head: 9 + up to 44 px
    assert xs[-1] + 9 + 44 <= 796
    assert min(b - a for a, b in itertools.pairwise(ys)) >= 28 and ys[-1] + 5 <= 296  # two plate lines (20 px) beside the head, above the wall of the ops room
    assert ys[0] - 24 >= 200  # below the counter


def test_the_night_desks_sit_between_the_dev_columns_and_clear_of_the_floor_edge():
    dev = re.search(r"DESK_ROWS\.forEach\(y => \[([\d, ]+)\]\.forEach\(x => addSlot\('dev'", PAGE)
    assert dev
    dev_xs = [int(n) for n in dev.group(1).split(",")]
    night = re.search(r"const NIGHT_Y = (\d+);\n\[([\d, ]+)\]\.forEach\(x => addSlot\('stale', x, NIGHT_Y", PAGE)
    assert night
    y, xs = int(night.group(1)), [int(n) for n in night.group(2).split(",")]
    assert y + 24 + 4 <= 386 - 4  # the plate ends well above the wall at the bottom edge: a night desk is not decoration at the border
    assert all(all(abs(x - d) >= 40 for d in dev_xs) for x in xs)  # nobody sleeps behind the plate of a dev desk
    assert "probably stopped" in PAGE and "'STALE'" in PAGE  # the sign that says so


def test_no_room_sign_or_plate_is_a_vacant_sign():
    assert "vacant" not in PAGE.lower()


def test_the_done_shelf_fits_on_the_back_wall():
    shelf = dict(re.findall(r"(\w+): (\d+)", re.search(r"const SHELF = \{([^}]*)\}", PAGE).group(1)))
    tiers = numbers(r"tiers: \[([\d, ]+)\]")
    assert int(shelf["x0"]) + int(shelf["per"]) * int(shelf["pitch"]) <= 786  # the switch lamp of the events module is at x 788
    assert int(shelf["bw"]) < int(shelf["pitch"]) and int(shelf["bw"]) >= 30  # a box is wide enough for a badge, a 4 digit id and a run time
    assert int(shelf["bh"]) >= 17  # two lines: the id in 8 px bold type and the run time
    assert tiers[-1] + int(shelf["bh"]) + 2 <= 40  # the planks end where the wall ends


def test_the_header_of_the_shelf_counts_and_says_how_many_do_not_fit():
    assert "'DONE ' + nDone" in PAGE and "overflow.shelf" in PAGE and "' more'" in PAGE


def test_plates_have_a_neutral_role_badge():
    assert "const ROLE_LETTER = { ceo: 'C', board: 'B', dev: 'D', qa: 'Q', research: 'R', ops: 'O' };" in PAGE
    badge = re.search(r"const BADGE_COL = '(#[0-9a-f]{6})'", PAGE).group(1)
    states = re.search(r"const HEADER_STATES = (\[.*\]);", PAGE).group(1)
    assert badge not in states and badge not in ("#e8a43a", "#e74c3c", "#3d8bd9", "#1fbf4a", "#5f5")
    assert "labelW(job.short, 8)" in PAGE  # 8 px bold ids
