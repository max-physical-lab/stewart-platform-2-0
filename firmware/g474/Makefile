# Host-side build of the G474 firmware core (core/*.c: plain C99, no HAL): the unit tests (build/<machine>/fwtest) and the
# shared library the Python parity tests load (tests/test_g474c_*.py). The target firmware is built by PlatformIO
# (platformio.ini). -D_DEFAULT_SOURCE: glibc hides M_PI under strict -std=c99 (macOS does not), so Linux builds need it. -ffp-contract=off: no fused multiply-add, so every double operation is the IEEE one the
# Python model does (the parity tests compare bits).
CC ?= cc
SP2_BUILD_MACHINE ?= stewart
FLAGS := -std=c99 -D_DEFAULT_SOURCE -Wall -Wextra -Wpedantic -Wno-unused-parameter -ffp-contract=off -O2 -g -fPIC -Icore -I../common -Imachines/$(SP2_BUILD_MACHINE) -Itest -Iinclude $(CFLAGS)
# (one directory per machine: objects of one are never another's)
B := build/$(SP2_BUILD_MACHINE)
BP := build-prof/$(SP2_BUILD_MACHINE)
CORE := $(wildcard core/*.c)
OBJ := $(CORE:core/%.c=$(B)/%.o)
# (BP: the core built with -DHAL_PROF, the measurement hooks in, #939)
OBJP := $(CORE:core/%.c=$(BP)/%.o)
UT := $(wildcard test/ut_*.c)
SIM := $(wildcard test/sim_*.c)
SHLIB := $(if $(filter Darwin,$(shell uname -s)),dylib,so)

# make compares modification times, so a source put back with its old time (cp -p, rsync -a, a backup copied over a mutation) looked up to date and
# the stale binary ran: a mutation run kept its mutated build and printed its old result (2026-12-12). The stamp is named by the sources' content: any
# change of content is a new stamp, newer than the objects, and everything rebuilds.
HASH := $(shell cat $(wildcard core/*.c core/*.h test/*.c test/*.h src/*.c src/*.h include/*.h ../common/*.h machines/*/*.h) Makefile | cksum | cut -d' ' -f1)
STAMP := $(B)/stamp-$(HASH)
$(STAMP): | $(B)
	rm -f $(B)/stamp-*
	touch $@

all: $(B)/fwtest $(B)/libg474sim.$(SHLIB)

$(B)/%.o: core/%.c $(wildcard core/*.h) $(wildcard ../common/*.h) $(wildcard machines/*/*.h) $(STAMP) | $(B)
	$(CC) $(FLAGS) -c $< -o $@

$(BP)/%.o: core/%.c $(wildcard core/*.h) $(wildcard ../common/*.h) $(wildcard machines/*/*.h) $(wildcard include/hal_skip.h) $(STAMP) | $(BP)
	$(CC) $(FLAGS) -DHAL_PROF -c $< -o $@

# the probe build's scenario against the plain build's (test/probe_scn.h): the hooks fill their fields and change nothing the core sends
$(BP)/fwprobe: test/probe_prof.c test/probe_scn.h $(wildcard test/ut*.h) include/hal_skip.h $(OBJP) $(STAMP) | $(BP)
	$(CC) $(FLAGS) -DHAL_PROF test/probe_prof.c $(OBJP) -lm -o $@

probe: $(BP)/fwprobe
	$(BP)/fwprobe

$(B)/fwtest: $(UT) test/ut.h $(wildcard test/*.h) src/hal_pwm.c src/hal_mpwr.c src/hal_halt.c machines/$(SP2_BUILD_MACHINE)/board.h $(OBJ) $(STAMP) | $(B)
	$(CC) $(FLAGS) $(UT) $(OBJ) -lm -o $@

$(B)/libg474sim.$(SHLIB): $(SIM) $(OBJ) $(wildcard test/*.h) $(STAMP) | $(B)
	$(CC) $(FLAGS) -shared $(SIM) $(OBJ) -lm -o $@

$(B):
	mkdir -p $(B)

$(BP):
	mkdir -p $(BP)

# every machine's unit tests (one directory each under machines/), or the one named on the command line
TESTED := $(if $(filter command,$(origin SP2_BUILD_MACHINE)),$(SP2_BUILD_MACHINE),$(notdir $(wildcard machines/*)))
test: $(TESTED:%=test-%)
test-%:
	$(MAKE) SP2_BUILD_MACHINE=$* unit

unit: $(B)/fwtest asan probe
	$(B)/fwtest

# the same unit tests under AddressSanitizer and UBSan (#564, #565: fw_boot's step_of read one past its table after a leg's boot was over, and only
# a sanitizer saw it). CFLAGS from the environment is appended to FLAGS above.
asan:
	CFLAGS="-fsanitize=address,undefined -fno-omit-frame-pointer -fno-sanitize-recover=undefined" $(MAKE) B=build-asan/$(SP2_BUILD_MACHINE) build-asan/$(SP2_BUILD_MACHINE)/fwtest
	build-asan/$(SP2_BUILD_MACHINE)/fwtest

clean:
	rm -rf build build-asan build-prof

.PHONY: all test unit asan probe clean
