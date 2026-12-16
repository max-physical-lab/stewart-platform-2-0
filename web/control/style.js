// The page's one inline-style writer (Phase 7). A dynamic value (a position, a size, a percent, a colour from data) is a custom property the
// stylesheet reads (web/look/geometry.css: `left: var(--win-x, auto)`); a state is a class or the hidden attribute. An unset value removes the
// property, so the stylesheet's own value applies again, as an empty inline style did. tests/control_inline_style_ast.test.mjs allows these
// two calls here and nowhere else in web/control.
export function setVar(el, name, value) { // returns the element, so a builder can take it in one expression
  if (!name.startsWith('--'))
    throw new TypeError(`setVar: ${name} is not a custom property`);
  if (value === '' || value == null)
    el.style.removeProperty(name);
  else el.style.setProperty(name, String(value));
  return el;
}
