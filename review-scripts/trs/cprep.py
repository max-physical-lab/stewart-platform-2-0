"""Throw-away: the C unit tests (cwd firmware/g474) rewritten so that each test function runs in its own process and says its result by name.
TR(name, call) forks, runs f under a time limit and prints `T <file>::<name> <0 | 1 | sigN> <s> <pid>`. A file in WHOLE is one test."""
import pathlib, re, sys
WHOLE = {'ut_dblops', 'ut_playout', 'ut_fuzz', 'ut_dcmp', 'ut_bootloop', 'ut_isr', 'ut_canbits', 'ut_accel_spacing'}
SETUP = {'ten_digit_counters'}   # fills the log the runner's own checks read
T = pathlib.Path('test')
names = {}
for p in sorted(T.glob('ut_*.c')):
    s = p.read_text()
    if p.stem == 'ut_main': continue
    for m in reversed(list(re.finditer(r'(?ms)^void (ut_\w+)\(void\) \{((?:[^\n]*(?= \}\n))|(?:\n.*?(?=^\})))', s))):
        body, runs = m[2], []
        if m[1] not in WHOLE:
            def rep(c):
                if c[2] in SETUP or not re.search(r'(?m)^static (?:inline )?void\s+%s\(' % c[2], s): return c[0]
                runs.append(c[2]); return '%sTR("%s::%s", %s(%s));' % (c[1], p.name, c[2], c[2], c[3])
            body = re.sub(r'(?m)^(\s*)RUN\((\w+)\);', lambda c: runs.append(c[2]) or '%sTR("%s::%s", RUN(%s));' % (c[1], p.name, c[2], c[2]), body)
            body = re.sub(r'(?m)(^\s*|\) |\{ )([a-z_]\w*)\(([^;{}]*)\);', rep, body)
        names[m[1]] = (p.name, runs); s = s[:m.start(2)] + body + s[m.end(2):]
    p.write_text(s)
h = (T / 'ut.h').read_text().replace('extern int ut_failures, ut_checks;', """extern int ut_failures, ut_checks, ut_leaf, ut_quiet;
int ut_child(const char *name);
#define TR(name, call) do { if (ut_child(name)) { call; fflush(stdout); _exit(ut_failures ? 1 : 0); } } while (0)""")
h = h.replace('            ut_failures++; \\\n', '            ut_failures++; \\\n            if (ut_quiet) { if (ut_leaf) _exit(1); break; } \\\n')
(T / 'ut.h').write_text(h.replace('#include <stdio.h>', '#include <stdio.h>\nvoid _exit(int);'))
s = (T / 'ut_main.c').read_text()
seq = '\n'.join(f'    TR("*{x}", {x}());' for x in re.findall(r'(?m)^    (ut_\w+)\(\);', s))
(T / 'ut_main.c').write_text("""#define TRS_BODY
#include "../../common/trs.h"
#include <errno.h>
#include <signal.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/time.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#include "ut.h"
int ut_failures, ut_checks, ut_leaf, ut_quiet;
static FILE *res;                 /* the results: `T name end seconds` */
static int *hung;                 /* shared: tests of this fault ended by their limit; after 3 the rest is not run (`H`) */
static char *only;                /* the names to run, each between two blanks; NULL: all */
static char limits[1 << 17];      /* ` name seconds` a test */
static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return (double)t.tv_sec + 1e-9 * (double)t.tv_nsec; }
int ut_child(const char *name) {  /* 1: in the child; the parent waits and writes how it ended */
    char key[256]; const char *l;
    snprintf(key, sizeof key, " %s ", name);
    if (only && !strstr(only, key)) return 0;
    if (*hung >= 3 && name[0] != '*') { fprintf(res, "T %s H 0 0\\n", name); fflush(res); return 0; }
    double limit = 60.0, t0 = now();
    if (ut_quiet && (l = strstr(limits, key))) limit = 0.3 + 10.0 * atof(l + strlen(key));
    if (name[0] == '*') limit = 100.0;
    fflush(stdout); fflush(res);
    pid_t p = fork();
    if (!p) {
        ut_failures = 0; ut_leaf = name[0] != '*'; trs_forget();
        struct itimerval v = {{0, 0}, {(time_t)limit, (suseconds_t)(1e6 * (limit - (double)(time_t)limit))}};
        signal(SIGALRM, SIG_DFL); setitimer(ITIMER_REAL, &v, NULL);
        return 1;
    }
    int st = 0; while (waitpid(p, &st, 0) < 0 && errno == EINTR) {}
    if (only && name[0] != '*' && WIFSIGNALED(st) && WTERMSIG(st) == SIGALRM) ++*hung;
    fprintf(res, "T %s %s%d %.4f %d\\n", name, WIFSIGNALED(st) ? "sig" : "", WIFSIGNALED(st) ? WTERMSIG(st) : WEXITSTATUS(st), now() - t0, (int)p); fflush(res);
    return 0;
}
static void all(void) {
""" + seq + """
}
/* fwtest RESULTS                 every test, no fault
 * fwtest RESULTS LIMITS JOBS     for each line `id name name ...` of JOBS those tests with that fault */
int main(int c, char **a) {
    res = fopen(a[1], "w"); if (!res) return 2;
    hung = mmap(NULL, sizeof *hung, PROT_READ | PROT_WRITE, MAP_SHARED | MAP_ANONYMOUS, -1, 0); if (hung == MAP_FAILED) return 2;
    if (c < 4) { all(); return 0; }
    FILE *f = fopen(a[2], "r"); if (!f) return 2;
    limits[fread(limits, 1, sizeof limits - 1, f)] = 0; fclose(f);
    f = fopen(a[3], "r"); if (!f) return 2;
    static char line[1 << 17]; double end = now() + atof(getenv("BUDGET") ? getenv("BUDGET") : "1e9");
    ut_quiet = 1;
    while (fgets(line, sizeof line, f) && now() < end) {
        char *sp = strchr(line, ' '); if (!sp) continue;
        for (char *q = sp; *q; q++) if (*q == '\\n') *q = ' ';
        only = sp; trs_m = atoi(line); *hung = 0;
        fprintf(res, "M %d\\n", trs_m); all();
    }
    fprintf(res, "END\\n"); fclose(res); return 0;
}
""")
print(sum(len(r) for _, r in names.values()), 'test functions in', len(names), 'files')
