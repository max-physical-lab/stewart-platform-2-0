/* Double comparisons on integer bits. The G474 has no double FPU, so `a < b` on doubles is a library call, and libgcc's (__aeabi_dcmplt ->
 * __aeabi_cdcmple -> __nedf2 ...) costs ~60-100 cycles each: the scheduler compares times dozens of times an event, 8 % of the CPU in ON (bench
 * profile 2026-11-25). IEEE 754 doubles order like their bits read as sign-magnitude integers: so a compare is a few instructions, with the
 * same answers (NaN unordered: every one false but != ; -0 == +0), exactly as firmware/g474/core/fw_cfg.h fw_lt & co. do for the core's own checks. The
 * linker routes every call to the library's through these (-Wl,--wrap in platformio.ini); the arguments arrive as the raw words the library
 * ABI passes a double in. In RAM like the rest of the hot code (link.ld). */
#include <stdint.h>

static inline int unord(uint64_t a, uint64_t b) { return (a << 1) > 0xFFE0000000000000ULL || (b << 1) > 0xFFE0000000000000ULL; }
static inline int64_t ord(uint64_t x) { return (int64_t)((x >> 63) ? 0x8000000000000000ULL - x : x); }

int __wrap___aeabi_dcmpeq(uint64_t a, uint64_t b) { return !unord(a, b) && ord(a) == ord(b); }
int __wrap___aeabi_dcmplt(uint64_t a, uint64_t b) { return !unord(a, b) && ord(a) < ord(b); }
int __wrap___aeabi_dcmple(uint64_t a, uint64_t b) { return !unord(a, b) && ord(a) <= ord(b); }
int __wrap___aeabi_dcmpgt(uint64_t a, uint64_t b) { return !unord(a, b) && ord(a) > ord(b); }
int __wrap___aeabi_dcmpge(uint64_t a, uint64_t b) { return !unord(a, b) && ord(a) >= ord(b); }
