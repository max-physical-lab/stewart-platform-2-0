// The control kit guard's exceptions (tests/control_kit_ast.test.mjs judges them; tests/control_kit_scan.mjs scans). A web/control
// hit that is not a kit control is allowed here, per (file, kind, exact source text): a changed line is a new hit, and a line that is
// gone leaves a stale entry, which fails. Only the exception kinds may appear here: title write, attr key, on-class, clickable, role, lock-bypass (kit-attrs has none:
// a kit control with such an attribute migrates). Each entry says what
// the node is instead of a kit control. A new exception is a reviewed change to this file, with its reason.
export const ALLOW = {
  "web/control/notice/notice.js": [
    { kind: "title write", text: "node.title = text",
      why: "a transient message's node (the console status line, the Now alarm, the desk toast): a text node, not a kit control; its title is the full message, which the line may cut (the kit's note writes its own title the same way)" },
  ],
   "web/control/calibrate/history.js": [
    { kind: "attr key", text: "title: r.reason ?? ''",
      why: "the reason span of a history row: text, not a control; its title is the full reason when the row cuts it short" },
  ],
  "web/control/calibrate/legs.js": [
    { kind: "attr key", text: "title: 'the drives\\' run current (calrun.current: drives off)'",
      why: "the Run current label: a text wrapper around the kit's field, not a control; its title is the drives' current" },
  ],
  "web/control/console/rate.js": [
    { kind: "clickable", text: "rate.addEventListener('dblclick', () => {\n    const v = Math.min(0, logMax);\n    sl.set(v);\n    show_(2 ** v);\n    ask(v);\n  })",
      why: "the TIME track's double-click sets 1× (or, when this computer cannot run 1×, its fastest: Math.min(0, logMax)); the kit slider has no reset control. The keyboard path is slow, stated plainly: the range's arrow keys step 0.01 log2 per press and Home goes to the range minimum, not to 1×, so a key reaches 1× only by many presses. A visible 1× button was not added: the tag rule allows one control per verb and widget (sim.timescale, bar.rate, the slider's), so a button would break it" },
    { kind: "title write", text: "time.title = 'simulated time ÷ real time (log). Hatched: past what this computer runs (max); asked there, it runs as fast as it can. Double-click: 1× (or, when this computer cannot run 1×, its fastest)'",
      why: "the TIME row's div: a text node, not a kit control; its title explains the time ratio and the hatched past-max range" },
  ],
  "web/control/hubswitch.js": [
    { kind: "title write", text: "s.a.title = how.title(h, v)",
      why: "the hub pickers' <a> (paintHubs, shared by the switcher and the routines page): a link, not a kit control (retitle takes a Lockable); its title is the hub's state" },
    { kind: "clickable", text: "a.addEventListener('click', (e) => { // a plain press on a hub this tab can move to: the line moves, the page stays\n        const h = last?.hubs?.find((r) => r.name === a.dataset.hub);\n        if (!onSwitch || !h || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0 || !a.hasAttribute('href') || !inPage(h, page))\n          return;\n        e.preventDefault();\n        onSwitch(h);\n        paint(last);\n      })",
      why: "the hub picker's <a>: a real link (Enter and click follow it; ⌘/Ctrl/Shift-click keep the browser's new tab or window), not a kit control; a plain press on a hub of the page's build moves this tab's line instead of loading its page (hubswitch.inPage), and every other press falls through to the link" },
  ],
  "web/control/inspect.js": [
    { kind: "title write", text: "legend.title = `${h.facets} heat facets on ${h.parts} parts, ${h.ms} ms`",
      why: "the heat legend: a div, not a kit control; its title is the heat facets summary" },
  ],
  "web/control/lease.js": [
    { kind: "attr key", text: "title: 'who drives the machine'",
      why: "the lease word: a span, not a kit control; its title says who may drive the machine (the lease chip's own text)" },
  ],
  "web/control/machinepill.js": [
    { kind: "attr key", text: "title: 'the machine this page commands'",
      why: "the machine badge: a span in the top bar, not a kit control; its title says which machine this page commands" },
    { kind: "title write", text: "document.title = `[${kind.toUpperCase()}] Stewart`",
      why: "the page's document title (the browser tab's name): not a control, so no kit element takes it; document.title is the one title written here" },
  ],
  "web/control/panels/now.js": [
    { kind: "title write", text: "node.title = text",
      why: "told() writes a text node's title equal to its text: the Now panel's word, say, detail and alarm are text, not kit controls" },
  ],
  "web/control/power.js": [
    { kind: "title write", text: "word.title = say.title = v.say",
      why: "the power word and say line: text nodes, not kit controls; their titles are the card's sentence" },
    { kind: "title write", text: "say.title = v.say",
      why: "the power word and say line: text nodes, not kit controls; their titles are the card's sentence" },
    { kind: "attr key", text: "title: d",
      why: "the per-leg drive cells: spans, not kit controls; each title names its leg's drive state" },
    { kind: "attr key", text: "title: `L${i} ${d}`",
      why: "the per-leg drive dots: <i> marks, not kit controls; each title names its leg's drive state" },
  ],
  "web/control/ui.js": [
    { kind: "lock-bypass", text: "region.inert = closed",
      why: "shut(): a fold region's whole body is inert (no focus, no clicks, while it closes), not a kit control; the fold is a section of the page, so the kit's lock (one control, its reason) does not fit it; its caller is web/replay/eyecam.js" },
  ],
  "web/control/viewcube.js": [
    { kind: "role", text: "tabindex: 0",
      why: "the cube's keyboard focus stop: the root takes the arrow keys (turn by 45°) and Home (the starting view), its keydown below; the root's role is group (not a control role) for the cube's named focus region, and its arrows are the documented keyboard path (the cells are pointer targets; the kit has no 3D picker)" },
    { kind: "attr key", text: "title: cellName(f, i, j)",
      why: "pointer/keyboard cube widget: its 3x3 cells are pointer targets (click turns to the cell's view, drag orbits) and the kit has no 3D picker; the root's arrow keys and Home are its keyboard path" },
  ],
  "web/control/viewcube-input.js": [
    { kind: "clickable", text: "root.addEventListener('keydown', (e) => {\n    if (e.target !== root || e.altKey || e.ctrlKey || e.metaKey)\n      return;\n    if (e.key === 'Home')\n      orbit.home();\n    else if (KEY_STEP[e.key]) {\n      // a step from where the turn under way ends (quick presses add up); a held key\n      // steps once each turn has ended, not on every repeat\n      if (!(e.repeat && orbit.turning())) {\n        const n = orbit.aim();\n        orbit.look(...nextView(n.az, n.el, ...KEY_STEP[e.key]));\n      }\n    } else\n      return;\n    e.preventDefault(); // the arrows would scroll\n  })",
      why: "the cube's keyboard path: the root's keydown takes the arrow keys (turn by 45°) and Home; the cells are pointer targets (click turns, drag orbits), so no hand-made node is clickable by key" },
  ],
  "web/control/win/addopts.js": [
    { kind: "attr key", text: "title: 'drag to move · hold Shift to snap'",
      why: "pointer drag moves the window and Shift snaps it while dragging; no keyboard alternative: moving a window is a desktop pointer feature (resizing too), and the kit has no drag handle" },
  ],
  "web/control/win/phone.js": [
    { kind: "clickable", text: "bar.addEventListener('click', (e) => {\n    if (/** @type {Element} */ (e.target).closest?.('.tools button'))\n      open(false);\n  })",
      why: "a delegated dismiss: a click on a button of the console's tools row (.tools: the Move | Hand seg, a kit seg whose options are buttons) shuts the ⋯ menu; the kit seg takes the press and the bar hears it, and Escape (onEscape above) closes the menu by key; not a kit control's own handler" },
    { kind: "attr key", text: "title: 'drag, or tap to step its height'",
      why: "pointer-only: a drag or a tap on the grabber steps the sheet between its detents; no keyboard path to the height (the segbar above picks the half, not the height), so the sheet's height has no key" },
  ],
  "web/control/page.js": [
    { kind: "clickable", text: "document.addEventListener('keydown', pal.shortcut)",
      why: "the ⌘K / Ctrl-K shortcut to the command palette: a keyboard alias of the palette's own kit button, a document key listener, not a clickable node" },
  ],
  "web/control/palette.js": [
    { kind: "clickable", text: "input.addEventListener('keydown', (e) => {\n    if (e.isComposing || e.keyCode === 229)\n      return; // an IME's composition: its keys (Enter picks a candidate, arrows move in it) are the IME's, not the palette's; Safari ends the composition before that Enter keydown, which then carries keyCode 229 and isComposing false\n    const hits = shown();\n    if (e.key === 'ArrowDown') {\n      sel = Math.min(sel + 1, hits.length - 1);\n      render();\n    }\n    else if (e.key === 'ArrowUp') {\n      sel = Math.max(sel - 1, 0);\n      render();\n    }\n    else if (e.key === 'Enter' && hits[sel])\n      pick(hits[sel]);\n    else if (e.key === 'Tab')\n      e.preventDefault(); // the input is the only tab stop: focus stays here, Shift+Tab too (a modal)\n  })",
      why: "the palette's keyboard path: the input (a kit text field) takes ↑/↓ to move the highlight and Enter to pick it; Tab is held in the input (a modal, focus does not leave for the page behind); an IME composition (isComposing, or Safari's keyCode 229 on the committing Enter) is left to the IME; Escape closes it (onEscape). The rows are kit buttons; no combobox pattern is claimed" },
    { kind: "clickable", text: "root.addEventListener('click', (e) => {\n    if (e.target === root)\n    close();\n  })",
      why: "the palette's backdrop: a click on the dim area outside the box closes it (a pointer dismiss); Escape closes it too, the keyboard path; no kit element is an overlay" },
  ],
  "web/control/pause.js": [
    { kind: "clickable", text: "document.addEventListener('keydown', (e) => { // Space while paused: Resume (not while typing in a field, nor mid-press)\n    if (!live())\n      return;\n    if (e.key === ' ' && shown === 'paused' && !busy() && !(/** @type {Element} */ (e.target)).closest?.('input, select, textarea, button')) {\n      e.preventDefault();\n      ask(false);\n    }\n    else if ((e.key === 'p' || e.key === 'P') && !e.ctrlKey && !e.metaKey && !e.altKey && !e.repeat // P: pause or resume\n      && !(/** @type {Element} */ (e.target)).closest?.('input, select, textarea'))\n      ask(!(shown === 'paused' || shown === 'pausing'));\n  })",
      why: "the pause keys: Space resumes while paused, P toggles pause; document shortcuts that duplicate the Pause and Resume kit buttons, not a clickable node" },
  ],
  "web/control/pointer.js": [
    { kind: "clickable", text: "window.addEventListener('keydown', (e) => {\n    if (e.key === 'Escape') {\n      pressEscape();\n      return;\n    }\n    const t = KEY[e.key?.toLowerCase()];\n    if (!t || e.repeat || e.ctrlKey || e.metaKey || e.altKey || e.shiftKey || typing(e))\n      return;\n    const back = borrowed?.back ?? tool(); // M held then D: the tool it was before the first\n    const r = use(t);\n    if (r.ok)\n      borrowed = { key: e.key.toLowerCase(), back, t0: performance.now() };\n    else if (r.reason)\n      say(r.reason); // M with Drag unavailable: why, said\n  })",
      why: "the tool keys: M and D pick Move or Disturb (held: the tool it borrowed until the key is released), Escape cancels; window shortcuts, the keyboard path of the tool choice" },
    { kind: "clickable", text: "window.addEventListener('keyup', (e) => {\n    if (!borrowed || e.key.toLowerCase() !== borrowed.key)\n      return;\n    if (performance.now() - borrowed.t0 < policy.pointer.hold) {\n      borrowed = null;\n      return;\n    } // a tap: the pick stays\n    borrowed.done = true; // a hold: back to the tool it was, now or when the press ends\n    if (!active)\n      finish();\n  })",
      why: "the keyup half of the tool keys: releasing a held M or D returns to the borrowed tool; a window key listener, not a clickable node" },
  ],
  "web/control/win/drag.js": [
    { kind: "clickable", text: "window.addEventListener('keydown', down)",
      why: "Shift while a window is dragged: it snaps the drag (window key listener); the grip is the pointer path and Shift its modifier, not a clickable node" },
    { kind: "clickable", text: "window.addEventListener('keyup', up)",
      why: "the keyup of Shift during a window drag: it ends the snap (window key listener); the grip is the pointer path, not a clickable node" },
  ],
};
