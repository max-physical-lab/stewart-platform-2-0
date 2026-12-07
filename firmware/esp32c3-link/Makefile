CFLAGS = -std=c99 -Wpedantic -I../common -Wall -Wextra -Werror
test:
	mkdir -p .pio
	cc $(CFLAGS) -o .pio/test_nmea_line test/test_nmea_line.c && .pio/test_nmea_line
	cc $(CFLAGS) -o .pio/test_otaline test/test_otaline.c && .pio/test_otaline
	cc $(CFLAGS) -o .pio/test_fanline test/test_fanline.c && .pio/test_fanline
.PHONY: test
