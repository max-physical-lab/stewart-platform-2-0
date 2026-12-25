"""Throw-away: plant every fault of the tested firmware C into one build, each behind a switch (environment TRS_M=<id>), as rsmut.py does for Rust.
  uv run --no-project --with tree-sitter --with tree-sitter-c python cmut.py ROOT TABLE [DROP]
Set A: the operators of Mull / cargo-mutants (binary, compound, unary, returned value, case left out). Set B: statement left out, condition forced, number or
constant changed, neighbour index, call swapped, flag swapped."""
import json, pathlib, re, sys
from tree_sitter import Language, Parser
import tree_sitter_c
P = Parser(Language(tree_sitter_c.language()))
ROOT = pathlib.Path(sys.argv[1]); TABLE = sys.argv[2]
DROP = set(json.load(open(sys.argv[3]))) if len(sys.argv) > 3 else set()
FILES = sorted((ROOT / 'firmware/g474/core').glob('*.c')) + [ROOT / 'firmware/g474/src' / x for x in ('hal_pwm.c', 'hal_mpwr.c', 'hal_halt.c', 'hal_dcmp.c')] + [ROOT / 'firmware/g474/include' / x for x in ('hal_skip.h', 'hal_isr.h')] \
    + [ROOT / 'firmware/common/nmea_line.h'] + [ROOT / 'firmware/esp32c3-link/src' / x for x in ('imuavg.h', 'linkcmd.h', 'otacmd.h', 'otaline.h')]
CMP = {'==': ['!='], '!=': ['=='], '<': ['==', '>', '<='], '>': ['==', '<', '>='], '<=': ['>', '<'], '>=': ['<', '>']}
BIN = {**CMP, '&&': ['||'], '||': ['&&'], '+': ['-', '*'], '-': ['+', '*'], '*': ['+', '/'], '/': ['*', '+'], '%': ['/', '+'], '<<': ['>>'], '>>': ['<<'], '&': ['|', '^'], '|': ['&', '^'], '^': ['|', '&']}
ASG = {'+=': ['-=', '='], '-=': ['+=', '='], '*=': ['/=', '='], '/=': ['*=', '='], '|=': ['&=', '='], '&=': ['|=', '='], '^=': ['|=', '&='], '<<=': ['>>='], '>>=': ['<<=']}
SWAP = {'fw_lt': ['fw_le', 'fw_gt'], 'fw_gt': ['fw_ge', 'fw_lt'], 'fw_le': ['fw_lt', 'fw_gt'], 'fw_ge': ['fw_gt', 'fw_lt'], 'fmin': ['fmax'], 'fmax': ['fmin'], 'fabs': [''], 'floor': ['ceil'], 'ceil': ['floor'], 'sin': ['cos'], 'cos': ['sin'],
        'isnan': ['!'], 'isfinite': ['!'], 'llround': ['(long long)'], 'lround': ['(long)'], 'fmod': ['']}
STAY = {'type_descriptor', 'primitive_type', 'type_identifier', 'sized_type_specifier', 'struct_specifier', 'enum_specifier', 'union_specifier', 'string_literal', 'char_literal', 'comment', 'sizeof_expression', 'offsetof_expression', 'preproc_def', 'preproc_function_def', 'preproc_include',
        'preproc_call', 'concatenated_string', 'parameter_list', 'field_identifier', 'storage_class_specifier', 'type_qualifier', 'array_declarator', 'function_declarator', 'pointer_declarator'}
rows = []; nid = [1]
class Out:
    __slots__ = ('b', 'r')
    def __init__(s, b=b'', r=()): s.b = b; s.r = list(r)
    def __add__(s, o):
        if isinstance(o, (bytes, str)): return Out(s.b + (o.encode() if isinstance(o, str) else o), s.r)
        k = len(s.b); return Out(s.b + o.b, s.r + [(a + k, e + k, i) for a, e, i in o.r])
class File:
    def __init__(f, path): f.src = path.read_bytes(); f.rel = str(path.relative_to(ROOT)); f.fn = ''; f.ret = ''; f.static = False
    def raw(f, n): return f.src[n.start_byte:n.end_byte]
    def row(f, node, sett, kind, alt, base):
        i = nid[0]; nid[0] += 1
        if i in DROP: return None
        rows.append(dict(id=i, base=base, set=sett, kind=kind, file=f.rel, line=node.start_point[0] + 1, col=node.start_point[1] + 1, fn=f.fn, was=f.raw(node)[:120].decode('utf8', 'replace'), alt=alt[:120].decode('utf8', 'replace')))
        return i
    def site(f, node, sett, kind, alts, orig):
        base = nid[0]; keep = [(k + 1, i, a) for k, a in enumerate(x if isinstance(x, bytes) else x.encode() for x in alts) if (i := f.row(node, sett, kind, a, base))]
        if not keep: return orig
        o = Out(b'(')
        for k, i, a in keep: o = o + b'TRS_S(%d, %d) == %d ? ' % (base, len(alts), k) + Out(b'(' + a + b')', [(0, len(a) + 2, i)]) + b' : '
        o = o + b'(' + orig + b'))'
        return Out(o.b, o.r + [(0, len(o.b), i) for _, i, _ in keep])
    def drop(f, n, orig):
        base = nid[0]; i = f.row(n, 'B', 'left out', b'{}', base)
        if not i: return orig
        o = Out(b'{ if (!TRS_S(%d, 1)) { ' % base) + orig + b' } }'; return Out(o.b, o.r + [(0, len(o.b), i)])
    def kids(f, n, only=None):
        o = Out(); at = n.start_byte
        for c in n.children: o = o + f.src[at:c.start_byte] + (f.r(c) if only is None or c.id in only else f.raw(c)); at = c.end_byte
        return o + f.src[at:n.end_byte]
    def r(f, n):
        if n.type in STAY: return Out(f.raw(n))
        g = getattr(f, 'x_' + n.type, None); return g(n) if g else f.kids(n)
    def x_binary_expression(f, n):
        l, op, rr = (n.child_by_field_name(x) for x in ('left', 'operator', 'right')); w = f.raw(op).decode(); o = f.kids(n)
        return f.site(op, 'A', 'binary', [b'(' + f.raw(l) + b') ' + a.encode() + b' (' + f.raw(rr) + b')' for a in BIN[w]], o) if w in BIN else o
    def x_assignment_expression(f, n):
        l, op, rr = (n.child_by_field_name(x) for x in ('left', 'operator', 'right')); w = f.raw(op).decode(); o = f.kids(n, {rr.id})
        return f.site(op, 'A', 'assign', [f.raw(l) + b' ' + a.encode() + b' ' + f.raw(rr) for a in ASG[w]], o) if w in ASG else o
    def x_unary_expression(f, n):
        o = f.kids(n); c = n.child_by_field_name('argument')
        return f.site(n, 'A', 'unary', [f.raw(c)], o) if f.raw(n)[:1] in (b'!', b'-', b'~') else o
    def x_update_expression(f, n):
        t = f.raw(n); return f.site(n, 'A', 'step', [t.replace(b'++', b'--') if b'++' in t else t.replace(b'--', b'++')], Out(t))
    def x_pointer_expression(f, n):
        return Out(f.raw(n)) if f.raw(n)[:1] == b'&' and n.child_by_field_name('argument').type in ('identifier', 'field_expression') else f.kids(n)
    def x_field_expression(f, n): return f.kids(n, {n.child_by_field_name('argument').id})
    def x_cast_expression(f, n): return f.kids(n, {n.child_by_field_name('value').id})
    def x_return_statement(f, n):
        v = [c for c in n.children if c.is_named and c.type != 'comment']
        if not v: return f.drop(n, Out(f.raw(n)))
        o = f.kids(n, {v[0].id}); vals = {'bool': ['true', 'false'], 'double': ['0.0', '1.0'], 'float': ['0.0f', '1.0f']}.get(f.ret, [] if '*' in f.ret or f.ret == '?' else ['0', '1'])
        vals = [x for x in vals if x.encode() != f.raw(v[0])]
        return Out(b'return ') + f.site(v[0], 'A', 'returned', vals, f.r(v[0])) + b';' if vals else o
    def x_expression_statement(f, n):
        o = f.kids(n); c = [c for c in n.children if c.is_named and c.type != 'comment']
        return f.drop(n, o) if c and c[0].type in ('call_expression', 'assignment_expression', 'update_expression', 'comma_expression') else o
    def x_break_statement(f, n): return f.drop(n, Out(f.raw(n)))
    def x_continue_statement(f, n): return f.drop(n, Out(f.raw(n)))
    def cond(f, n, alts):
        c = n.child_by_field_name('condition'); o = Out(); at = n.start_byte
        for k in n.children:
            if k.id == c.id:
                e = [x for x in k.children if x.is_named and x.type != 'comment'][0] if k.type == 'parenthesized_expression' else k
                p = f.src[k.start_byte:e.start_byte], f.src[e.end_byte:k.end_byte]; x = Out(p[0]) + f.site(e, 'B', 'condition', alts, f.r(e)) + p[1]
            else: x = f.r(k)
            o = o + f.src[at:k.start_byte] + x; at = k.end_byte
        return o + f.src[at:n.end_byte]
    def x_if_statement(f, n): return f.cond(n, ['1', '0'])
    def x_while_statement(f, n): return f.cond(n, ['0'])
    def x_conditional_expression(f, n): return f.cond(n, ['1', '0'])
    def x_for_statement(f, n):
        d = n.child_by_field_name('initializer'); return f.kids(n, {c.id for c in n.children if d is None or c.id != d.id})
    def x_case_statement(f, n):
        v = n.child_by_field_name('value'); return f.kids(n, {c.id for c in n.children if v is None or c.id != v.id})
    def x_declaration(f, n):
        return Out(f.raw(n)) if any(c.type == 'storage_class_specifier' for c in n.children) else f.kids(n)
    def x_init_declarator(f, n): return f.kids(n, {n.child_by_field_name('value').id})
    def number(f, n):
        t = f.raw(n).decode(); return f.site(n, 'B', 'number', ['TRS_UP(%s)' % t, 'TRS_DOWN(%s)' % t], Out(f.raw(n)))
    def x_number_literal(f, n): return f.number(n)
    def x_identifier(f, n):
        w = f.raw(n).decode()
        return f.number(n) if re.fullmatch(r'[A-Z][A-Z0-9_]+', w) and w not in ('NAN', 'INFINITY', 'NULL', 'FW_N', 'FW_NB', 'M_PI') else Out(f.raw(n))
    def flag(f, n): return f.site(n, 'B', 'flag', ['false' if n.type == 'true' else 'true'], Out(f.raw(n)))
    x_true = x_false = flag
    def x_subscript_expression(f, n):
        a, i = n.child_by_field_name('argument'), n.child_by_field_name('index')
        return (Out(f.raw(a)) if a.type in ('identifier', 'field_expression') else f.r(a)) + f.src[a.end_byte:i.start_byte] + (f.site(i, 'B', 'index', ['TRS_BESIDE(%s)' % f.raw(i).decode()], Out(f.raw(i))) if i.type == 'identifier' else Out(f.raw(i)) if i.type == 'number_literal' else f.r(i)) + f.src[i.end_byte:n.end_byte]
    def x_call_expression(f, n):
        fn, args = n.child_by_field_name('function'), n.child_by_field_name('arguments'); w = f.raw(fn).decode()
        o = Out(f.raw(fn)) + f.src[fn.end_byte:args.start_byte] + f.kids(args)
        return f.site(n, 'B', 'call', [s.encode() + (f.raw(n) if s == '!' else f.raw(args)) for s in SWAP[w]], o) if w in SWAP else o
    def x_function_definition(f, n):
        d = n.child_by_field_name('declarator'); ptr = ''
        while d.type == 'pointer_declarator': ptr += '*'; d = d.child_by_field_name('declarator')
        if d.type != 'function_declarator': return Out(f.raw(n))
        f.fn = f.raw(d.child_by_field_name('declarator')).decode(); f.ret = f.raw(n.child_by_field_name('type')).decode() + ptr
        if re.match(r'(fw_\w+|struct .*|uwake|skip_\w+|\w+_t)$', f.ret) and not re.match(r'u?int\d*_t|size_t|ssize_t', f.ret): f.ret = '?'
        b = n.child_by_field_name('body'); o = Out(f.src[n.start_byte:b.start_byte]); k = f.kids(b)
        if f.ret == 'void' and b.named_child_count:
            i = f.row(b, 'A', 'fn value', b'return', nid[0])
            if i: k = Out(b'{ if (TRS_S(%d, 1)) return;' % i, [(0, 30, i)]) + Out(k.b[1:], [(a - 1, e - 1, j) for a, e, j in k.r])
        f.fn = ''; return o + k
    def file(f):
        s = re.sub(rb'FW_STR\((\w+)\)', lambda m: b'"' + b'_' * (len(m[0]) - 2) + b'"', f.src)
        s = re.sub(rb'(?m)^    FIELD\(.*$', lambda m: b';'.ljust(len(m[0])), s)
        root = P.parse(s).root_node; assert not root.has_error, f.rel
        def items(n):
            o = Out(); at = n.start_byte
            for c in n.children:
                o = o + f.src[at:c.start_byte] + (f.x_function_definition(c) if c.type == 'function_definition' else items(c) if c.type in ('preproc_ifdef', 'preproc_if', 'preproc_else', 'preproc_elif') else Out(f.raw(c))); at = c.end_byte
            return o + f.src[at:n.end_byte]
        return Out(f.src[:root.start_byte]) + items(root) + f.src[root.end_byte:]
TRS = '''/* throw-away: which fault is on (TRS_M), and which switches were passed (TRS_REACH: a file, one number a line) */
#ifndef TRS_H
#define TRS_H
extern int trs_m;
int trs_init(void);
void trs_reach(int base);
static inline int trs_s(int base, int n) {
    int m = trs_m < 0 ? trs_init() : trs_m;
    if (m == 0) { trs_reach(base); return 0; }
    return m >= base && m < base + n ? m - base + 1 : 0;
}
#define TRS_S(b, n) trs_s(b, n)
#define TRS_UP(x) _Generic((x), double: (x) == 0 ? 1e-3 : (x) * 1.25, float: (x) == 0 ? 1e-3f : (x) * 1.25f, default: (x) + 1)
#define TRS_DOWN(x) _Generic((x), double: (x) == 0 ? -1e-3 : (x) * 0.8, float: (x) == 0 ? -1e-3f : (x) * 0.8f, default: (x) - 1)
#define TRS_BESIDE(i) ((i) == 0 ? 1 : (i) - 1)
#ifdef TRS_BODY
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
int trs_m = -1;
static int trs_fd = -1;
static unsigned char trs_seen[%d];
int trs_init(void) {
    const char *m = getenv("TRS_M"), *p = getenv("TRS_REACH");
    if (p) trs_fd = open(p, O_WRONLY | O_CREAT | O_APPEND, 0644);
    return trs_m = m ? atoi(m) : 0;
}
void trs_forget(void) { for (unsigned i = 0; i < sizeof trs_seen; i++) trs_seen[i] = 0; }
void trs_reach(int base) {
    if (trs_seen[base]) return;
    trs_seen[base] = 1;
    if (trs_fd >= 0) { char t[64]; int k = snprintf(t, sizeof t, "%%d %%d\\n", (int)getpid(), base); if (write(trs_fd, t, (size_t)k) != k) return; }
}
#endif
#endif
'''
regions = {}
for p in FILES:
    f = File(p); o = f.file()
    head = b'#include "%s"\n#line 1\n' % str(ROOT.resolve() / 'firmware/common/trs.h').encode()
    p.write_bytes(head + o.b); regions[f.rel] = [(a + len(head), e + len(head), i) for a, e, i in o.r]
(ROOT / 'firmware/common/trs.h').write_text(TRS % (nid[0] + 1))
with open(TABLE, 'w') as t:
    for x in rows: t.write(json.dumps(x) + '\n')
json.dump(regions, open(TABLE + '.regions', 'w'))
import collections
print(len(rows), 'faults', dict(collections.Counter(('g474 ' if 'g474' in x['file'] else 'esp ') + x['set'] for x in rows)))
