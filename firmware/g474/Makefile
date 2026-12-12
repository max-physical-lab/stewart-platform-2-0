# Host-side build of the G474 firmware core (core/*.c: plain C99, no HAL): the unit tests (build/fwtest) and the
# shared library the Python parity tests load (tests/test_g474c_*.py). The target firmware is built by PlatformIO
# (platformio.ini). -D_DEFAULT_SOURCE: glibc hides M_PI under strict -std=c99 (macOS does not), so Linux builds need it. -ffp-contract=off: no fused multiply-add, so every double operation is the IEEE one the
# Python model does (the parity tests compare bits).
CC ?= cc
CFLAGS := -std=c99 -D_DEFAULT_SOURCE -Wall -Wextra -Wpedantic -Wno-unused-parameter -ffp-contract=off -O2 -g -fPIC -Icore -I../common -Itest -Iinclude $(CFLAGS)
B := build
CORE := $(wildcard core/*.c)
OBJ := $(CORE:core/%.c=$(B)/%.o)
UT := $(wildcard test/ut_*.c)
SIM := $(wildcard test/sim_*.c)
SHLIB := $(if $(filter Darwin,$(shell uname -s)),dylib,so)

all: $(B)/fwtest $(B)/libg474sim.$(SHLIB)

$(B)/%.o: core/%.c $(wildcard core/*.h) $(wildcard ../common/*.h) | $(B)
	$(CC) $(CFLAGS) -c $< -o $@

$(B)/fwtest: $(UT) test/ut.h $(wildcard test/*.h) src/hal_fan.c src/hal_mpwr.c include/board.h $(OBJ) | $(B)
	$(CC) $(CFLAGS) $(UT) $(OBJ) -lm -o $@

$(B)/libg474sim.$(SHLIB): $(SIM) $(OBJ) $(wildcard test/*.h) | $(B)
	$(CC) $(CFLAGS) -shared $(SIM) $(OBJ) -lm -o $@

$(B):
	mkdir -p $(B)

test: $(B)/fwtest asan
	$(B)/fwtest

# the same unit tests under AddressSanitizer (#564: fw_boot's step_of read one past its table after a leg's boot was over, and only
# a sanitizer saw it; UBSan is not on yet: it stops at fw_app.c:65, see the issue filed with this change). CFLAGS from the environment is appended to the base flags above.
asan:
	CFLAGS="-fsanitize=address -fno-omit-frame-pointer" $(MAKE) B=build-asan build-asan/fwtest
	build-asan/fwtest

clean:
	rm -rf $(B)

.PHONY: all test asan clean
