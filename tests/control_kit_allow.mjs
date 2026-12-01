// The control kit guard's exceptions (tests/control_kit_ast.test.mjs judges them; tests/control_kit_scan.mjs scans). A web/control
// hit that is not a kit control is allowed here, per (file, kind, exact source text): a changed line is a new hit, and a line that is
// gone leaves a stale entry, which fails. Only the exception kinds may appear here: title write, attr key, on-class. Each entry says what
// the node is instead of a kit control. A new exception is a reviewed change to this file, with its reason.
export const ALLOW = {
  "web/control/bench/gauge.js": [
    { kind: "title write", text: "box.title = `the motion space's z: ${num(lo_, 1)} … ${num(hi_, 1)} mm`",
      why: "the Z gauge's box: a div, not a kit control; its title is the motion space's z range, read by hover" },
  ],
  "web/control/calibrate/history.js": [
    { kind: "attr key", text: "title: r.reason ?? ''",
      why: "the reason span of a history row: text, not a control; its title is the full reason when the row cuts it short" },
  ],
  "web/control/calibrate/legs.js": [
    { kind: "attr key", text: "title: 'the drives\\' run current (calrun.current: drives off)'",
      why: "the Run current label: a text wrapper around the kit's field, not a control; its title is the drives' current" },
  ],
  "web/control/console.js": [
    { kind: "title write", text: "time.title = 'simulated time ÷ real time (log). Hatched: past what this computer runs (max); asked there, it runs as fast as it can. Double-click: 1×'",
      why: "the TIME row's div: a text node, not a kit control; its title explains the time ratio and the hatched past-max range" },
    { kind: "title write", text: "status.title = t",
      why: "the status line: a text node, not a kit control; its title is the status text, which the line may cut" },
  ],
  "web/control/hubswitch.js": [
    { kind: "title write", text: "s.a.title = !h.up ? `${v.label}: its hub does not answer (${h.why ?? 'down'})` : h.self ? `${v.label}: this tab's machine`\n        : `open ${v.label}'s playground in this tab (⌘/Ctrl-click: a new tab)`",
      why: "the hub switch's <a>: a link, not a kit control (retitle takes a Lockable); its title is the hub's state" },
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
    { kind: "title write", text: "word.title = say.textContent = say.title = v.say",
      why: "the power word and say line: text nodes, not kit controls; their titles are the card's sentence" },
    { kind: "title write", text: "say.title = v.say",
      why: "the power word and say line: text nodes, not kit controls; their titles are the card's sentence" },
    { kind: "attr key", text: "title: d",
      why: "the per-leg drive cells: spans, not kit controls; each title names its leg's drive state" },
    { kind: "attr key", text: "title: `L${i} ${d}`",
      why: "the per-leg drive dots: <i> marks, not kit controls; each title names its leg's drive state" },
  ],
  "web/control/viewcube.js": [
    { kind: "attr key", text: "title: cellName(f, i, j)",
      why: "the view cube's 3x3 cells: divs the cube draws, not kit controls; each title names its face cell" },
  ],
  "web/control/win/desk.js": [
    { kind: "on-class", text: "toast.classList.add('on')",
      why: "the toast's visible state is hwc's desk.css .toast.on (look, pinned); renaming it needs an hwc change and a pin bump first" },
    { kind: "on-class", text: "toast.classList.remove('on')",
      why: "the toast's visible state is hwc's desk.css .toast.on (look, pinned); renaming it needs an hwc change and a pin bump first" },
    { kind: "attr key", text: "title: 'drag to move · hold Shift to snap'",
      why: "the window's grip: a drag handle the kit has no element for; its title is the drag and snap gesture" },
  ],
  "web/control/win/phone.js": [
    { kind: "attr key", text: "title: 'drag, or tap to step its height'",
      why: "the sheet's grabber: a drag handle the kit has no element for; its title is the gesture's hint" },
  ],
};
