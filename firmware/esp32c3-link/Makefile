CFLAGS = -std=c99 -Wpedantic -I../common -Wall -Wextra -Werror
test:
	mkdir -p .pio
	cc $(CFLAGS) -o .pio/test_nmea_line test/test_nmea_line.c && .pio/test_nmea_line
	cc $(CFLAGS) -o .pio/test_otaline test/test_otaline.c && .pio/test_otaline
	cc $(CFLAGS) -o .pio/test_imuavg test/test_imuavg.c && .pio/test_imuavg
	cc $(CFLAGS) -o .pio/test_otacmd test/test_otacmd.c && .pio/test_otacmd
	cc $(CFLAGS) -o .pio/test_linkcmd test/test_linkcmd.c && .pio/test_linkcmd
.PHONY: test
