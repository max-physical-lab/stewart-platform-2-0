#include "ut.h"

int ut_failures, ut_checks;

int main(void) {
    ut_codec();
    ut_wire();
    ut_config();
    ut_core();
    ut_buserr();
    ut_boot();
    printf("%d checks, %d failed\n", ut_checks, ut_failures);
    return ut_failures ? 1 : 0;
}
