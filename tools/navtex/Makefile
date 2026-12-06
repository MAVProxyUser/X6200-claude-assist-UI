# Host test of the NAVTEX app's receivers (src/navtex/sitorb.c: SITOR-B; src/navtex/dsc.c: MF/HF DSC) on audio made
# here: `make` builds and runs navtex_test. `./navtex_test wav navtex|dsc OUT.wav RATE` writes the same audio for the
# bench (navtex-dsc feeds it to the radios in place of their receivers).
TOP    := ../..
SRC    := $(TOP)/src
CFLAGS := -std=gnu11 -Wall -Wextra -O2 -g -I $(SRC)
OURS   := $(SRC)/navtex/sitorb.c $(SRC)/navtex/dsc.c
HDRS   := $(SRC)/navtex/sitorb.h $(SRC)/navtex/dsc.h

all: test

navtex_test: navtex_test.c $(OURS) $(HDRS)
	$(CC) $(CFLAGS) -o $@ navtex_test.c $(OURS) -lm

test: navtex_test
	./navtex_test

clean:
	rm -f navtex_test
	rm -rf navtex_test.dSYM
