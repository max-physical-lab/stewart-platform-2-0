// Every key web/ reads off the host's hello and frame, followed through aliases (#811): `p0 = f.host.power` … `p0?.held`, also when the object is
// passed on to another file's function (`power.frame(f.host.power)` -> `frame(p) { p0 = p }`). The TypeScript checker (the lint's own) resolves
// the names and the called signatures; a fixed point carries each object's path along assignments, ?? || ?:, spreads, destructuring and arguments.
// Roots: a name `hello`, `frame` or `f` (the frame), `host` (the frame's host block), and the first parameter of a function under a `hello:` or
// `frame:` key (the window registry's steps). Prints [{file, paths: ["host.power.held", …]}], one entry per read; paths are the places it may read.
import path from 'node:path';
import ts from 'typescript';

const ROOT = process.cwd();
const DEPTH = 5; // segments: deeper is a loop (x = x.next), no frame key is that deep
const config = ts.getParsedCommandLineOfConfigFile(path.join(ROOT, 'tsconfig.json'), {}, { ...ts.sys, onUnRecoverableConfigFileDiagnostic: () => {} });
// the shared modules (hwc/control) where the installed package has them: .hwc-web is lint's own link, absent in a fresh checkout
const hwcControl = path.join(process.env.HWC_WEB, 'control') + path.sep;
config.options.paths['hwc/*'] = [path.join(process.env.HWC_WEB, '*')];
const program = ts.createProgram(config.fileNames, config.options);
const checker = program.getTypeChecker();
const web = path.join(ROOT, 'web') + path.sep;
const nameOf = (f) => (path.resolve(f).startsWith(hwcControl) ? `hwc/control/${path.relative(hwcControl, f)}` : path.relative(ROOT, f));
const sources = program.getSourceFiles().filter((s) => {
  const f = path.resolve(s.fileName);
  return (f.startsWith(web) || f.startsWith(hwcControl)) && !/\/(vendor|assets)\//.test(s.fileName);
});

const held = new Map(); // a declaration -> the paths its value may be
let changed = true;

const add = (decl, paths) => {
  if (!decl) return;
  const set = held.get(decl) ?? held.set(decl, new Set()).get(decl);
  for (const p of paths) if (!set.has(p) && p.split('.').length <= DEPTH) { set.add(p); changed = true; }
};

const stepKey = (decl) => { // 'hello' | 'frame' | null: `decl` is the first parameter of a function under that key
  if (!ts.isParameter(decl) || decl.parent.parameters[0] !== decl) return null;
  const owner = decl.parent.parent;
  const key = ts.isPropertyAssignment(owner) ? owner.name.getText() : null;
  return key === 'hello' || key === 'frame' ? key : null;
};

// the root names: `frame` is '' (only .host and .sim of it are the contract's)
const NAMED = { hello: 'hello', frame: '', f: '', host: 'host' };

function paths(e) {
  const out = new Set();
  const all = (...es) => { for (const x of es) for (const p of paths(x)) out.add(p); return out; };
  if (ts.isParenthesizedExpression(e)) return all(e.expression);
  if (ts.isIdentifier(e)) {
    const decl = checker.getSymbolAtLocation(e)?.valueDeclaration;
    const step = decl ? stepKey(decl) : null;
    if (step) out.add(step === 'hello' ? 'hello' : '');
    for (const p of (decl && held.get(decl)) ?? []) out.add(p);
    if (!out.size && Object.hasOwn(NAMED, e.text)) out.add(NAMED[e.text]);
    return out;
  }
  if (ts.isPropertyAccessExpression(e)) {
    for (const base of paths(e.expression)) {
      const key = e.name.text;
      if (base) out.add(`${base}.${key}`);
      else if (key === 'host' || key === 'sim') out.add(key);
    }
    return out;
  }
  if (ts.isBinaryExpression(e)) {
    const op = e.operatorToken.kind;
    if (op === ts.SyntaxKind.QuestionQuestionToken || op === ts.SyntaxKind.BarBarToken) return all(e.left, e.right);
    if (op === ts.SyntaxKind.AmpersandAmpersandToken || op === ts.SyntaxKind.EqualsToken) return all(e.right);
    return out;
  }
  if (ts.isConditionalExpression(e)) return all(e.whenTrue, e.whenFalse);
  if (ts.isObjectLiteralExpression(e)) return all(...e.properties.filter(ts.isSpreadAssignment).map((p) => p.expression)); // a literal keeps what it spreads: {drives: [], ...block}
  return out;
}

// `{ a, b: c } = value` (a declaration or a parameter): each name reads the key off the value
function destructure(pattern, from, read) {
  if (!ts.isObjectBindingPattern(pattern)) return;
  for (const el of pattern.elements) {
    if (el.dotDotDotToken) { add(el, from); continue; }
    const key = (el.propertyName ?? el.name).getText();
    const got = [...from].flatMap((p) => (p ? [`${p}.${key}`] : key === 'host' || key === 'sim' ? [key] : []));
    read(el, got);
    if (ts.isIdentifier(el.name)) add(el, got);
    else destructure(el.name, new Set(got), read);
  }
}

function walk(node, read) {
  if (ts.isVariableDeclaration(node) && node.initializer) {
    if (ts.isIdentifier(node.name)) add(node, paths(node.initializer));
    else destructure(node.name, paths(node.initializer), read);
  } else if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.EqualsToken && ts.isIdentifier(node.left)) {
    add(checker.getSymbolAtLocation(node.left)?.valueDeclaration, paths(node.right));
  } else if (ts.isCallExpression(node)) {
    const params = checker.getResolvedSignature(node)?.declaration?.parameters ?? [];
    node.arguments.forEach((arg, i) => {
      const param = params[i];
      if (!param?.name) return;
      const from = paths(arg);
      if (ts.isIdentifier(param.name)) add(param, from);
      else destructure(param.name, from, read);
    });
  } else if (ts.isPropertyAccessExpression(node)) read(node, [...paths(node)]);
  ts.forEachChild(node, (child) => walk(child, read));
}

while (changed) {
  changed = false;
  for (const s of sources) walk(s, () => {});
}
const reads = new Map(); // a node -> its entry (a destructured argument is met once per call)
for (const s of sources)
  walk(s, (node, got) => {
    if (!got.length) return;
    const entry = reads.get(node) ?? reads.set(node, { file: nameOf(s.fileName), paths: new Set() }).get(node);
    for (const p of got) entry.paths.add(p);
  });
console.log(JSON.stringify([...reads.values()].map((r) => ({ file: r.file, paths: [...r.paths] }))));
