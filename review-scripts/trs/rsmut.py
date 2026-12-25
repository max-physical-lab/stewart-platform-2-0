"""Throw-away: plant every fault of rtcore's two crates into one build, each behind a switch (`trs::s(base, n)`, environment TRS_M=<id>).
  uv run --no-project --with tree-sitter --with tree-sitter-rust python rsmut.py ROOT TABLE [DROP]
rewrites ROOT/rtcore/crates/*/src in place, writes TABLE (a JSON line a fault: id, set, kind, file, line, fn, was, alt, regions) and leaves out the ids in DROP.
Set A: cargo-mutants 27's operators (function value, binary, compound, unary, match arm, match guard). Set B: other kinds (statement left out,
condition forced, number or constant changed, neighbour index, method swapped, flag swapped, Some lost)."""
import json, pathlib, re, sys
from tree_sitter import Language, Parser
import tree_sitter_rust
P = Parser(Language(tree_sitter_rust.language()))
ROOT = pathlib.Path(sys.argv[1]); TABLE = sys.argv[2]
DROP = set(json.load(open(sys.argv[3]))) if len(sys.argv) > 3 else set()
CMP = {'==': ['!='], '!=': ['=='], '<': ['==', '>', '<='], '>': ['==', '<', '>='], '<=': ['>'], '>=': ['<']}
BIN = {**CMP, '&&': ['||'], '||': ['&&'], '+': ['-', '*'], '-': ['+', '/'], '*': ['+', '/'], '/': ['%', '*'], '%': ['/', '+'], '<<': ['>>'], '>>': ['<<'], '&': ['|', '^'], '|': ['&', '^'], '^': ['|', '&']}
ASG = {'+=': ['-=', '*='], '-=': ['+=', '/='], '*=': ['+=', '/='], '/=': ['%=', '*='], '%=': ['/=', '+='], '|=': ['&=', '^='], '&=': ['|=', '^='], '^=': ['|=', '&='], '<<=': ['>>='], '>>=': ['<<=']}
SWAP = {'min': 'max', 'max': 'min', 'floor': 'ceil', 'ceil': 'floor', 'is_some': 'is_none', 'is_none': 'is_some', 'is_ok': 'is_err', 'is_err': 'is_ok', 'sin': 'cos', 'cos': 'sin', 'any': 'all', 'all': 'any',
        'first': 'last', 'last': 'first', 'saturating_sub': 'wrapping_sub', 'wrapping_sub': 'saturating_sub', 'wrapping_add': 'wrapping_sub', 'abs': '', 'sqrt': '', 'is_empty': '!', 'is_finite': '!', 'is_nan': '!', 'min_by': 'max_by',
        'to_le_bytes': 'to_be_bytes', 'from_le_bytes': 'from_be_bytes', 'to_degrees': '', 'to_radians': '', 'rem_euclid': '', 'clamp': '', 'swap': '-', 'take': 'clone'}
NOGO = {'macro_invocation', 'const_item', 'static_item', 'attribute_item', 'inner_attribute_item', 'use_declaration', 'type_item', 'line_comment', 'block_comment', 'type_arguments', 'struct_item', 'enum_item', 'string_literal',
        'raw_string_literal', 'char_literal', 'type_identifier', 'primitive_type', 'reference_type', 'generic_type', 'array_type', 'tuple_type', 'scoped_type_identifier', 'parameters', 'closure_parameters', 'const_block',
        'tuple_struct_pattern', 'struct_pattern', 'or_pattern', 'tuple_pattern', 'ref_pattern', 'range_pattern', 'captured_pattern', 'reference_pattern', 'slice_pattern', 'mut_pattern'}
rows = []; nid = [1]
class Out:
    """bytes with the regions of the faults in them"""
    __slots__ = ('b', 'r')
    def __init__(s, b=b'', r=()): s.b = b; s.r = list(r)
    def __add__(s, o):
        if isinstance(o, (bytes, str)): return Out(s.b + (o.encode() if isinstance(o, str) else o), s.r)
        k = len(s.b); return Out(s.b + o.b, s.r + [(a + k, e + k, i) for a, e, i in o.r])
def region(o, ids): return Out(o.b, o.r + [(0, len(o.b), i) for i in ids])
class File:
    def __init__(f, path):
        f.path = path; f.src = path.read_bytes(); f.rel = str(path.relative_to(ROOT)); f.t = 'crate::trs' if 'sp2-core' in f.rel else 'sp2_core::trs'; f.fn = ''
    def raw(f, n): return f.src[n.start_byte:n.end_byte]
    def site(f, node, sett, kind, alts, orig, brace=False):
        """orig (Out) or one of the alts (bytes), by the switch; each alt is one fault"""
        base = nid[0]; keep = []
        for k, a in enumerate(alts):
            i = nid[0]; nid[0] += 1
            if i in DROP: continue
            rows.append(dict(id=i, base=base, set=sett, kind=kind, file=f.rel, line=node.start_point[0] + 1, col=node.start_point[1] + 1, fn=f.fn, was=f.raw(node)[:120].decode('utf8', 'replace'), alt=(a if isinstance(a, bytes) else a.encode())[:120].decode('utf8', 'replace')))
            keep.append((k + 1, i, a if isinstance(a, bytes) else a.encode()))
        if not keep: return orig
        o = Out(('(match %s::s(%d, %d) { ' % (f.t, base, len(alts))).encode())
        for k, i, a in keep: o = o + region(Out(b'%d => ' % k + (b'{ ' + a + b' }' if brace else a) + b', '), [i])
        o = o + b'_ => ' + orig + b' })'
        return region(o, [i for _, i, _ in keep])
    def kids(f, n, only=None):
        """n's text with its children rendered"""
        o = Out(); at = n.start_byte
        for c in n.children:
            o = o + f.src[at:c.start_byte]
            fld = None
            o = o + (f.r(c) if (only is None or c.id in only) else f.raw(c)); at = c.end_byte
        return o + f.src[at:n.end_byte]
    def r(f, n):
        t = n.type
        if t in NOGO: return Out(f.raw(n))
        g = getattr(f, 'x_' + t, None)
        return g(n) if g else f.kids(n)
    # ---- set A
    def x_binary_expression(f, n):
        l, op, rr = n.child_by_field_name('left'), n.child_by_field_name('operator'), n.child_by_field_name('right')
        w = f.raw(op).decode(); o = f.kids(n)
        return f.site(op, 'A', 'binary', [b'(' + f.raw(l) + b') ' + a.encode() + b' (' + f.raw(rr) + b')' for a in BIN[w]], o) if w in BIN else o
    def x_compound_assignment_expr(f, n):
        l, op, rr = n.child_by_field_name('left'), n.child_by_field_name('operator'), n.child_by_field_name('right')
        w = f.raw(op).decode()
        o = f.kids(n, {rr.id})
        return f.site(op, 'A', 'assign', [f.raw(l) + b' ' + a.encode() + b' ' + f.raw(rr) for a in ASG.get(w, [])], o)
    def x_unary_expression(f, n):
        o = f.kids(n); c = n.children[-1]
        return f.site(n, 'A', 'unary', [f.raw(c)], o) if f.raw(n)[:1] in b'!-' and f.raw(n)[:1] != b'*' else o
    def x_match_block(f, n):
        arms = [c for c in n.children if c.type == 'match_arm']
        wild = any(f.raw(a.child_by_field_name('pattern')).strip() == b'_' for a in arms)
        o = Out(); at = n.start_byte
        for c in n.children:
            o = o + f.src[at:c.start_byte] + (f.arm(c, wild) if c.type == 'match_arm' else Out(f.raw(c))); at = c.end_byte
        return o + f.src[at:n.end_byte]
    def arm(f, n, wild):
        p = n.child_by_field_name('pattern'); g = p.child_by_field_name('condition')
        v = n.child_by_field_name('value')
        head = f.src[n.start_byte:(g.start_byte if g else p.end_byte)]; isw = f.raw(p).strip() == b'_'
        guard = None
        if g is not None:
            letty = g.type in ('let_chain', 'let_condition')
            guard = Out(f.raw(g)) if letty else f.site(g, 'A', 'guard', ['true', 'false'], f.r(g))
        o = Out(head)
        if wild and not isw:
            i = nid[0]; nid[0] += 1
            if i not in DROP:
                rows.append(dict(id=i, base=i, set='A', kind='arm', file=f.rel, line=n.start_point[0] + 1, col=n.start_point[1] + 1, fn=f.fn, was=f.raw(p)[:120].decode('utf8', 'replace'), alt='(arm left out)'))
                sw = region(Out(('%s::s(%d, 1) == 0' % (f.t, i)).encode()), [i])
                o = o + (b'' if g is not None else b' if ') + sw + ((Out(b' && ') + guard) if guard is not None else b'')
            elif guard is not None: o = o + guard
        elif guard is not None: o = o + guard
        end = g.end_byte if g is not None else p.end_byte
        return o + f.src[end:v.start_byte] + f.r(v) + f.src[v.end_byte:n.end_byte]
    # ---- set B
    def x_expression_statement(f, n):
        c = n.children[0]; o = f.kids(n)
        if c.type in ('call_expression', 'assignment_expression', 'compound_assignment_expr', 'try_expression', 'return_expression', 'break_expression', 'continue_expression') and f.raw(n).rstrip().endswith(b';'):
            return Out(b'') + f.site(n, 'B', 'left out', [b'{}'], Out(b'{ ') + o + b' }') + b';'
        return o
    def cond(f, n, alts):
        c = n.child_by_field_name('condition')
        if c.type in ('let_condition', 'let_chain'): return f.kids(n)
        o = Out(); at = n.start_byte
        for k in n.children:
            o = o + f.src[at:k.start_byte] + (f.site(k, 'B', 'condition', alts, f.r(k)) if k.id == c.id else f.r(k)); at = k.end_byte
        return o + f.src[at:n.end_byte]
    def x_if_expression(f, n): return f.cond(n, ['true', 'false'])
    def x_while_expression(f, n): return f.cond(n, ['false'])
    def x_let_condition(f, n):
        v = n.child_by_field_name('value'); return f.kids(n, {v.id})
    def x_let_declaration(f, n):
        ids = {c.id for c in (n.child_by_field_name('value'), n.child_by_field_name('alternative')) if c is not None}
        return f.kids(n, ids)
    def x_for_expression(f, n):
        return f.kids(n, {n.child_by_field_name('value').id, n.child_by_field_name('body').id})
    def x_closure_expression(f, n): return f.kids(n, {n.child_by_field_name('body').id})
    def x_type_cast_expression(f, n): return f.kids(n, {n.child_by_field_name('value').id})
    def x_array_expression(f, n):
        l = n.child_by_field_name('length'); return f.kids(n, {c.id for c in n.children if l is None or c.id != l.id})
    def x_assignment_expression(f, n): return f.kids(n, {n.child_by_field_name('right').id})
    def x_reference_expression(f, n):
        v = n.child_by_field_name('value')
        return Out(f.raw(n)) if v.type in ('identifier', 'float_literal', 'integer_literal', 'boolean_literal', 'scoped_identifier', 'index_expression') else f.kids(n)
    def number(f, n): return f.site(n, 'B', 'number', ['%s::up(%s)' % (f.t, f.raw(n).decode()), '%s::down(%s)' % (f.t, f.raw(n).decode())], Out(f.raw(n)))
    def x_float_literal(f, n): return f.number(n)
    def x_integer_literal(f, n): return f.number(n)
    def x_identifier(f, n):
        w = f.raw(n).decode(); w = w.split('::')[-1]
        if re.fullmatch(r'[A-Z][A-Z0-9_]+', w) and w not in ('NAN', 'INFINITY', 'NEG_INFINITY', 'EPSILON', 'LEGS'): return f.number(n)
        return Out(f.raw(n))
    x_scoped_identifier = x_identifier
    def x_boolean_literal(f, n): return f.site(n, 'B', 'flag', [b'false' if f.raw(n) == b'true' else b'true'], Out(f.raw(n)))
    def x_index_expression(f, n):
        a, i = [c for c in n.children if c.type not in ('[', ']')][:2]
        o = Out(f.raw(a)) if a.type in ('identifier', 'field_expression') else f.r(a)
        return o + f.src[a.end_byte:i.start_byte] + (f.site(i, 'B', 'index', ['%s::beside(%s)' % (f.t, f.raw(i).decode())], Out(f.raw(i))) if i.type == 'identifier' else f.r(i) if i.type != 'integer_literal' else Out(f.raw(i))) + f.src[i.end_byte:n.end_byte]
    def x_field_expression(f, n):
        v = n.child_by_field_name('value'); return f.kids(n, {v.id})
    def x_field_initializer(f, n):
        v = n.child_by_field_name('value'); return f.kids(n, {v.id})
    def x_call_expression(f, n):
        fn, args = n.child_by_field_name('function'), n.child_by_field_name('arguments')
        if fn.type == 'field_expression':
            o = f.r(fn) + f.src[fn.end_byte:args.start_byte] + f.kids(args)
            w = f.raw(fn.child_by_field_name('field')).decode(); v = f.raw(fn.child_by_field_name('value')); s = SWAP.get(w)
            if s is None or not f.fn: return o
            alt = v if s == '' else b'!(' + f.raw(n) + b')' if s == '!' else None if s == '-' else v + b'.' + s.encode() + f.raw(args)
            return f.site(fn, 'B', 'method', [alt], o) if alt else o
        o = Out(f.raw(fn) if fn.type != 'parenthesized_expression' else f.r(fn).b) + f.src[fn.end_byte:args.start_byte] + f.kids(args)
        return f.site(n, 'B', 'some lost', [b'None'], o) if f.raw(fn) == b'Some' else o
    # ---- items
    def x_function_item(f, n):
        mods = b' '.join(f.raw(c) for c in n.children if c.type == 'function_modifiers'); body = n.child_by_field_name('body')
        if b'const' in mods.split() or not body: return Out(f.raw(n))
        was, f.fn = f.fn, f.raw(n.child_by_field_name('name')).decode()
        o = Out(f.src[n.start_byte:body.start_byte + 1]); inner = f.kids(body); inner = Out(inner.b[1:], [(a - 1, e - 1, i) for a, e, i in inner.r])
        rt = n.child_by_field_name('return_type')
        vals = values(f.raw(rt).decode()) if rt else ['()']
        if f.fn not in ('new', 'default', 'fmt', 'main', 'drop') and body.named_child_count and vals:
            o = o + b' ' + f.site(body, 'A', 'fn value', ['return ' + v for v in vals], Out(b'{}'), brace=True) + b';'
        f.fn = was; return o + inner
    def tested(f, n):
        """is the item under #[cfg(test)] or #[test]"""
        p = n.prev_sibling
        while p is not None and p.type in ('attribute_item', 'line_comment', 'block_comment'):
            if p.type == 'attribute_item' and re.search(rb'cfg\(.*\btest\b|^#\[test', f.raw(p)): return True
            p = p.prev_sibling
        return False
    def file(f):
        root = P.parse(f.src).root_node; assert not root.has_error, f.rel
        def items(n):
            o = Out(); at = n.start_byte
            for c in n.children:
                o = o + f.src[at:c.start_byte]
                if f.tested(c): o = o + f.raw(c)
                elif c.type == 'function_item': o = o + f.x_function_item(c)
                elif c.type in ('impl_item', 'trait_item', 'mod_item', 'declaration_list'): o = o + items(c)
                else: o = o + f.raw(c)
                at = c.end_byte
            return o + f.src[at:n.end_byte]
        o = Out(f.src[:root.start_byte]) + items(root) + f.src[root.end_byte:]
        return o
def split(s):
    d = 0; r = ['']
    for c in s:
        d += c in '<([' ; d -= c in '>)]'
        if c == ',' and d == 0: r.append('')
        else: r[-1] += c
    return [x.strip() for x in r if x.strip()]
def values(t, deep=0):
    t = t.strip()
    if t in ('!',) or t.startswith('impl') : return []
    if t == 'bool': return ['true', 'false']
    if t == 'f64' or t == 'f32': return ['0.0', '1.0', '-1.0']
    if re.fullmatch(r'[u](8|16|32|64|128|size)', t): return ['0', '1']
    if re.fullmatch(r'[i](8|16|32|64|128|size)', t): return ['0', '1', '-1']
    if t == 'String': return ['String::new()']
    if t in ('&str', "&'static str"): return ['""']
    if m := re.fullmatch(r'(?:\w+::)*Option<(.*)>', t, re.S): return ['None'] + ['Some(%s)' % v for v in values(m[1], deep + 1)[:2]]
    if m := re.fullmatch(r'(?:\w+::)*Result<(.*)>', t, re.S): return ['Ok(%s)' % v for v in values(split(m[1])[0], deep + 1)[:2]]
    if m := re.fullmatch(r'\[(.*); *([\w:]+)\]', t, re.S): return ['[%s; %s]' % (v, m[2]) for v in values(m[1], deep + 1)[:2]]
    if t == '()': return ['()']
    if t.startswith('(') : 
        parts = [values(x, deep + 1) for x in split(t[1:-1])]
        return ['(%s)' % ', '.join(p[0] for p in parts)] if all(parts) else []
    if t.startswith('&'): return []
    return ['Default::default()']
TRS = '''//! throw-away: which fault is on (TRS_M), and which were passed (TRS_REACH: a file, one switch number a line)
use std::io::Write;
use std::sync::OnceLock;
use std::sync::atomic::{AtomicBool, AtomicU32, Ordering::Relaxed};
static M: AtomicU32 = AtomicU32::new(u32::MAX);
static R: OnceLock<Option<std::fs::File>> = OnceLock::new();
static SEEN: [AtomicBool; %d] = [const { AtomicBool::new(false) }; %d];
#[cold]
fn init() -> u32 {
    let v = std::env::var("TRS_M").ok().and_then(|s| s.parse().ok()).unwrap_or(0);
    R.get_or_init(|| std::env::var_os("TRS_REACH").and_then(|p| std::fs::OpenOptions::new().append(true).create(true).open(p).ok()));
    M.store(v, Relaxed);
    v
}
#[inline]
pub fn s(base: u32, n: u32) -> u32 {
    let mut m = M.load(Relaxed);
    if m == u32::MAX { m = init(); }
    if m == 0 { reach(base); return 0; }
    if m >= base && m < base + n { m - base + 1 } else { 0 }
}
fn reach(base: u32) {
    if !SEEN[base as usize].load(Relaxed) && !SEEN[base as usize].swap(true, Relaxed) {
        if let Some(Some(f)) = R.get() {
            let mut b = [b' '; 7]; b[6] = 10; let (mut k, mut v) = (5, base);
            loop { b[k] = 48 + (v %% 10) as u8; v /= 10; if v == 0 { break; } k -= 1; }
            let _ = (&*f).write_all(&b);
        }
    }
}
pub trait Num: Copy { fn up(self) -> Self; fn down(self) -> Self; }
macro_rules! int { ($($t:ty)*) => { $(impl Num for $t { fn up(self) -> Self { self.wrapping_add(1) } fn down(self) -> Self { self.wrapping_sub(1) } })* } }
int!(u8 u16 u32 u64 u128 usize i8 i16 i32 i64 i128 isize);
impl Num for f64 { fn up(self) -> Self { if self == 0.0 { 1e-3 } else { self * 1.25 } } fn down(self) -> Self { if self == 0.0 { -1e-3 } else { self * 0.8 } } }
impl Num for f32 { fn up(self) -> Self { if self == 0.0 { 1e-3 } else { self * 1.25 } } fn down(self) -> Self { if self == 0.0 { -1e-3 } else { self * 0.8 } } }
pub fn up<T: Num>(v: T) -> T { v.up() }
pub fn down<T: Num>(v: T) -> T { v.down() }
pub fn beside(i: usize) -> usize { if i == 0 { 1 } else { i - 1 } }
'''
regions = {}
for p in sorted((ROOT / 'rtcore/crates').glob('*/src/**/*.rs')):
    q = str(p.relative_to(ROOT))
    if '/tests/' in q or q.endswith(('tests.rs', '/trs.rs')): continue
    o = File(p).file(); p.write_bytes(o.b)
    regions[q] = o.r
(ROOT / 'rtcore/crates/sp2-core/src/trs.rs').write_text(TRS % (nid[0] + 1, nid[0] + 1))
lib = ROOT / 'rtcore/crates/sp2-core/src/lib.rs'
lib.write_text(lib.read_text().replace('pub mod clock;', '#[allow(warnings)]\npub mod trs;\npub mod clock;', 1))
with open(TABLE, 'w') as t:
    for x in rows: t.write(json.dumps(x) + '\n')
json.dump(regions, open(TABLE + '.regions', 'w'))
import collections
print(len(rows), 'faults', dict(collections.Counter((x['file'].split('/')[2] + ' ' + x['set']) for x in rows)))
