// kr-order: 160
'use strict';
// kr office module "tour": a short guided walk through the rooms of the office.
// One step per room or prop: the room is lit (the rest of the world is dimmed, the room gets an outline) and a card in a band above
// the office says in two or three sentences what the room shows. Back, Next and Skip are buttons; with the focus on the card the
// arrow keys step, Enter or Space press the focused button and Esc skips. The card is not a modal: the office stays visible and usable.
// It opens by itself on the first visit only (the single pref "tour-seen", a boolean: no job data is stored), never under
// #still=1 or in an automated browser, and again from the Office extras panel ("Take the office tour"), or with #tour=1 in the address.
// The text is fixed in this file; nothing from a job is shown. The office stays read-only.
(function () {
  const NAME = 'tour', SEEN = 'tour-seen';
  // Rectangles are in world pixels. The annex rooms are read from api.rooms at init; the office rooms are the floors drawn by office.js.
  const STEPS = [
    { id: 'office', title: 'Welcome to the office', rect: [0, 0, 800, 390],
      text: 'Every kr job is a person at a desk. The room tells you the role, the colour tells you the state, and the page only reads: nothing here starts, stops or changes a job. Press Next to walk through the rooms.' },
    { id: 'ceo', title: 'CEO corner office', rect: [0, 40, 170, 140],
      text: 'Jobs started with the CEO role sit here. A vacant sign means no job has that role right now.' },
    { id: 'boardroom', title: 'Boardroom', rect: [172, 40, 306, 140],
      text: 'Board and judge jobs meet at the long table. A kr flow is drawn as a blueprint on the wall: plan, work, test, review and integrate.' },
    { id: 'qa', title: 'QA lab and the boards', rect: [480, 40, 320, 140],
      text: 'Test and QA jobs sit here. The two small boards on its back wall are the task board (jobs by state) and the pull request board (branches that were pushed). Click one to open it in full.' },
    { id: 'boards', title: 'Task board and pull request board', rect: [528, 44, 194, 46],
      text: 'The left prop counts jobs per column: running, blocked, done and failed. The right one lists the newest pushed branches. Both open a larger dialog with filters.' },
    { id: 'dev', title: 'Dev open space and hot desks', rect: [0, 184, 536, 202],
      text: 'Most jobs are developers. When their rows are full, extra jobs take the hot desks along the bottom. A lamp on a desk means a job is running there, and a red lamp or a stop sign means it failed or is blocked.' },
    { id: 'research', title: 'Research library', rect: [590, 180, 210, 106],
      text: 'Research jobs read, search and summarise here between shelves of books.' },
    { id: 'ops', title: 'Ops', rect: [590, 286, 210, 104],
      text: 'Operations jobs work in hard hats next to the server racks.' },
    { id: 'lobby', title: 'Lobby', rect: [536, 270, 50, 120],
      text: 'When every desk is taken, jobs wait on the lobby rug. The door at the bottom is where jobs walk out once they are finished.' },
    { id: 'wall', title: 'Back wall', room: 'wall',
      text: 'The clock, the calendar and the job banner count jobs that are running, finished today and failed today, from the jobs the page has loaded.' },
    { id: 'warroom', title: 'War room', room: 'warroom',
      text: 'Each kr fan or kr flow batch gets a table with one seat per job and a progress bar, so you see a whole batch at a glance.' },
    { id: 'servers', title: 'Server room', room: 'serverroom',
      text: 'One rack per session that kr recorded. The lights show how long it has been idle, and the meter counts toward the 8 hour session limit. Racks can show a copyable kr stop command.' },
    { id: 'lounge', title: 'Lounge and trophies', room: 'lounge',
      text: 'Finished jobs rest in the break room. The shelf keeps records of the loaded jobs: fastest job, longest green streak, biggest diff and most guard blocks survived.' },
    { id: 'mailroom', title: 'Mail room', room: 'mailroom',
      text: 'An envelope runs here when a job is resumed or a batch hands over. A cat wanders the aisles and sleeps by the busiest job.' },
    { id: 'ledger', title: 'Accountant and ledger', room: 'ledger',
      text: 'The accountant estimates the spend today from run times and list prices. Kiro credits are not in the data, so they are not included.' },
    { id: 'gallery', title: 'Guard wall and replay', room: 'gallery',
      text: 'The cork board pins the messages the kr-guard blocked, most frequent first. Below it, the replay strip plays back the loaded day. That is the whole office: reopen this tour from Office extras at any time.' },
  ];

  function clampStep(i, n) { return Math.max(0, Math.min(n - 1, Math.floor(Number(i) || 0))); }
  // the four dim bands around a rectangle inside a W x H world (pure: tested without a browser)
  function dimBands(r, W, H) {
    const x = Math.max(0, r[0]), y = Math.max(0, r[1]), x2 = Math.min(W, r[0] + r[2]), y2 = Math.min(H, r[1] + r[3]);
    return [[0, 0, W, y], [0, y2, W, H - y2], [0, y, x, y2 - y], [x2, y, W - x2, y2 - y]].filter(b => b[2] > 0 && b[3] > 0);
  }
  function shouldAutoOpen(o) { return !o.seen && !o.still && !o.automated && !o.timeline; }

  let drawNow = null;
  krOffice.register({
    name: NAME,
    drawFront(ctx, t, api) { if (drawNow) drawNow(ctx, t, api); },
    testing: { STEPS, clampStep, dimBands, shouldAutoOpen },
    init(api) {
      const th = api.theme, W = 1200, H = 390;
      const steps = STEPS.map(s => {
        let rect = s.rect;
        if (s.room) { try { const r = api.rooms.get(s.room); rect = [r.x, r.y, r.w, r.h]; } catch (e) { rect = null; } }
        return { id: s.id, title: s.title, text: s.text, rect };
      }).filter(s => s.rect);
      let at = 0, card = null, opener = null;
      const slots = {};

      api.css(
        '#kroTour { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 14px; padding: 6px 12px; background: ' + th.panel + '; color: ' + th.ink + ';' +
        ' border-bottom: 2px solid ' + th.accent + '; }' +
        '#kroTour .kt-text { flex: 1 1 320px; min-width: 0; }' +
        '#kroTour .kt-text strong { color: ' + th.accent + '; display: block; }' +
        '#kroTour .kt-text span { display: block; max-width: 70em; }' +
        '#kroTour .kt-btns { display: flex; gap: 6px; align-items: center; }' +
        '#kroTour .kt-n { color: ' + th.muted + '; font-size: 11px; min-width: 4.5em; text-align: right; }' +
        '.kro-tourx h3 { margin: 10px 0 4px; font-size: 13px; color: ' + th.accent + '; }' +
        '.kro-tourx p { margin: 0 0 6px; font-size: 12px; color: ' + th.muted + '; }');

      const el = api.el;
      function render() {
        const s = steps[at];
        slots.title.textContent = s.title;
        slots.body.textContent = s.text;
        slots.n.textContent = (at + 1) + ' of ' + steps.length;
        slots.back.disabled = at === 0;
        slots.next.textContent = at === steps.length - 1 ? 'Done' : 'Next';
      }
      function close(remember) {
        if (!card) return;
        if (remember) api.prefs.set(SEEN, true);
        card.remove(); card = null; drawNow = null;
        const back = opener; opener = null;
        if (back && back.focus && document.contains(back)) back.focus();
      }
      function go(d) {
        if (d > 0 && at === steps.length - 1) { close(true); return; }
        at = clampStep(at + d, steps.length); render();
      }
      function open(from) {
        if (card) { at = 0; render(); return; }
        at = 0; opener = from || document.activeElement;
        slots.title = el('strong'); slots.body = el('span'); slots.n = el('span', { className: 'kt-n' });
        slots.back = el('button', { type: 'button', text: 'Back', on: { click: () => go(-1) } });
        slots.next = el('button', { type: 'button', text: 'Next', on: { click: () => go(1) } });
        const skip = el('button', { type: 'button', text: 'Skip tour', title: 'Close the tour (Esc)', on: { click: () => close(true) } });
        card = el('section', { id: 'kroTour', role: 'region', 'aria-label': 'Office tour' }, [
          el('div', { className: 'kt-text', 'aria-live': 'polite' }, [slots.title, slots.body]),
          el('div', { className: 'kt-btns' }, [slots.n, slots.back, slots.next, skip]),
        ]);
        card.addEventListener('keydown', ev => {
          if (ev.key === 'Escape') { ev.preventDefault(); ev.stopPropagation(); close(true); }
          else if (ev.key === 'ArrowRight') { ev.preventDefault(); go(1); }
          else if (ev.key === 'ArrowLeft') { ev.preventDefault(); go(-1); }
        });
        const main = document.querySelector('main');
        if (main && main.parentNode) main.parentNode.insertBefore(card, main); else document.body.appendChild(card);
        render();
        slots.next.focus();
        drawNow = (ctx, t) => {
          const r = steps[at].rect;
          ctx.fillStyle = th.panel; ctx.globalAlpha = 0.72;
          dimBands(r, W, H).forEach(b => ctx.fillRect(b[0], b[1], b[2], b[3]));
          ctx.globalAlpha = 1; ctx.strokeStyle = th.accent;
          ctx.lineWidth = t > 0 && Math.floor(t * 2) % 2 ? 1 : 2;   // a slow blink; still under reduced motion and #still=1 (t is 0)
          ctx.strokeRect(r[0] + 1, r[1] + 1, r[2] - 2, r[3] - 2);
        };
      }

      // Re-open from the Office extras panel: m-ambience builds it, this adds one section when it appears.
      const extras = document.getElementById('kroExtras');
      if (!extras) {
        const hdr = document.querySelector('header');
        if (hdr) hdr.appendChild(el('button', { id: 'kroTourBtn', type: 'button', text: 'Tour', title: 'A short walk through the rooms', on: { click: () => open(document.activeElement) } }));
      }
      const watch = new MutationObserver(list => {
        list.forEach(m => m.addedNodes.forEach(n => {
          if (!n.querySelector) return;
          const dlg = n.querySelector('.kro-dialog'), head = dlg && dlg.querySelector('.kro-head strong'), body = dlg && dlg.querySelector('.kro-body');
          if (!head || head.textContent !== 'Office extras' || !body || body.querySelector('.kro-tourx')) return;
          const go1 = el('button', { type: 'button', text: 'Take the office tour', on: { click: () => {
            const x = dlg.querySelector('.kro-head button'); if (x) x.click();   // closes the panel and returns the focus to its opener
            open(document.getElementById('kroExtras'));
          } } });
          body.appendChild(el('section', { className: 'kro-tourx' }, [el('h3', { text: 'Tour' }),
            el('p', { text: 'A short walk that lights each room and says what it shows.' }), go1]));
        }));
      });
      watch.observe(document.body, { childList: true });

      const auto = shouldAutoOpen({ seen: api.prefs.get(SEEN, false) === true, still: api.flag('still') === '1',
        automated: !!navigator.webdriver, timeline: false });
      if (api.flag('tour') === '1' || auto) open(extras);
    },
  });
})();
