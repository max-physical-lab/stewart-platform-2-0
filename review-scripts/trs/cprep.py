"""Throw-away: the C unit tests (cwd firmware/g474) rewritten so that each test function runs in its own process and says its result by name.
RUN(f) forks, runs f under a time limit and prints `T <file>::<name> <failed checks | crash N>`. A file in WHOLE is one test."""
import pathlib, re, sys
WHOLE = {'ut_dblops', 'ut_playout', 'ut_fuzz', 'ut_dcmp', 'ut_bootloop', 'ut_isr', 'ut_canbits', 'ut_accel_spacing'}
T = pathlib.Path('test')
names = {}
for p in sorted(T.glob('ut_*.c')):
    s = p.read_text()
    if p.stem == 'ut_main': continue
    for m in reversed(list(re.finditer(r'(?ms)^void (ut_\w+)\(void\) \{((?:[^\n]*(?= \}\n))|(?:\n.*?(?=^\})))', s))):
        body, runs = m[2], []
        if m[1] not in WHOLE:
            def rep(c):
                if not re.search(r'(?m)^static (?:inline )?void\s+%s\(' % c[2], s): return c[0]
                runs.append(c[2]); return '%sTR("%s::%s", %s(%s));' % (c[1], p.name, c[2], c[2], c[3])
            body = re.sub(r'(?m)^(\s*)RUN\((\w+)\);', lambda c: runs.append(c[2]) or '%sTR("%s::%s", RUN(%s));' % (c[1], p.name, c[2], c[2]), body)
            body = re.sub(r'(?m)(^\s*|\) |\{ )([a-z_]\w*)\(([^;{}]*)\);', rep, body)
        names[m[1]] = (p.name, runs); s = s[:m.start(2)] + body + s[m.end(2):]
    p.write_text(s)
h = (T / 'ut.h').read_text().replace('extern int ut_failures, ut_checks;', '''extern int ut_failures, ut_checks;
int ut_child(const char *name, int limit_s);
#define TR(name, call) do { if (ut_child(name, 20)) { call; fflush(stdout); _exit(ut_failures > 250 ? 250 : ut_failures); } } while (0)''')
(T / 'ut.h').write_text(h.replace('#include <stdio.h>', '#include <stdio.h>\n#include <unistd.h>'))
s = (T / 'ut_main.c').read_text()
s = re.sub(r'(?m)^    (ut_\w+)\(\);', r'    TR("*\1", ut_failures = 0; \1());', s)
s = s.replace('int main(void) {', '''#include <signal.h>
#include <stdlib.h>
#include <sys/wait.h>
int ut_child(const char *name, int limit_s) { /* 1: in the child; the parent waits and prints how it ended */
    fflush(stdout);
    pid_t p = fork();
    if (!p) { ut_failures = 0; signal(SIGALRM, SIG_DFL); alarm(name[0] == '*' ? 120 : (unsigned)limit_s); return 1; }
    int st = 0; waitpid(p, &st, 0);
    if (WIFSIGNALED(st)) printf("T %s sig%d\\n", name, WTERMSIG(st));
    else printf("T %s %d\\n", name, WEXITSTATUS(st));
    return 0;
}
int main(void) {''')
(T / 'ut_main.c').write_text(s)
print(sum(len(r) for _, r in names.values()), 'test functions in', len(names), 'files', file=sys.stderr)
for k, (f, r) in names.items(): print(k, f, len(r), file=sys.stderr)
