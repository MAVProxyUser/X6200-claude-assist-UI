#!/bin/bash
#
# Builds what the Sentry's VHF/UHF screens and AIRSPACE need for an SDR on the HOST port (an RTL-SDR, a HackRF, a
# bladeRF) on this computer, against the sysroot tools/cross_x6200/setup.sh made, into build/x6200/rtlsdr:
#   - librtlsdr from rtl-sdr-blog (it knows the RTL-SDR Blog V4's R828D as well as the R820T sticks), static, with
#     DETACH_KERNEL_DRIVER so a DVB-T driver holding the stick is let go;
#   - libhackrf (Great Scott Gadgets' hackrf, the tag of the HackRF firmware it is used with), static: only the
#     library, none of its tools (hackrf_transfer transmits);
#   - libbladeRF (Nuand's), shared: x6x00-rtlspec opens it at run time, so it runs without it; with its
#     analogdevicesinc submodule for the bladeRF 2.0. No FPGA images: Nuand's, put by hand in /mnt/bladerf (or the
#     board's own flash, bladeRF-cli -L) as docs/MANUAL.md says;
#   - rtl_test, to say which stick and tuner is plugged in;
#   - x6x00-rtlspec, the daemon that owns the device (tools/rtlspec; the radio's zlib for Meteor's PNGs);
#   - x6x00-df, the KrakenSDR's direction finder for page I (the submodule tools/rtlspec/x6x00-df);
#   - dump1090-fa (FlightAware), headless use only: its curses display calls go to stubs of our own (curses.h and
#     nocurses.c below), so it needs no ncurses on the radio. The X6200's image has libncurses.so.6, the X6100's
#     libncursesw.so.6 only: linked against the X6200's, the one installed on the X6100 never started (2026-12-04 to
#     12-06: AIRSPACE "OPENING ITS PORT" for ever, /tmp/dump1090.log "libncurses.so.6: cannot open").
# The radio's libusb-1.0 is linked dynamically; libusb.h comes from libusb's 1.0.26 tag.
#
#     tools/rtlsdr/build.sh              then tools/rtlsdr/install.sh [root@radio]
#
set -euo pipefail
TOP=$(cd "$(dirname "$0")/../.." && pwd)
B=$TOP/build/x6200/rtlsdr
SR=$TOP/build/x6200/sysroot
DUMP1090_TAG=v11.1
LIBUSB_TAG=v1.0.26
HACKRF_TAG=v2024.02.1               # the firmware of the HackRF it was made for (2024.02.1); buildroot's package the same
BLADERF_TAG=libbladeRF_v2.6.0
[ -d "$SR/usr/lib/arm-linux-gnueabihf" ] || { echo "run tools/cross_x6200/setup.sh first"; exit 1; }
mkdir -p "$B/inc/libusb-1.0" "$B/out/lib" "$B/out/include" "$B/out/bin"

# rtl-sdr-blog at the commit the release's buildroot package takes, with the same patches (a stick pulled out
# mid-stream left libusb looping for ever in libusb_close)
RTLSDR_MK=$TOP/buildroot/br2_external/package/rtlsdr-blog/rtlsdr-blog.mk
RTLSDR_REV=$(sed -n 's/^RTLSDR_BLOG_VERSION = //p' "$RTLSDR_MK")
if [ ! -d "$B/rtl-sdr-blog" ]; then
    git clone -q https://github.com/rtlsdrblog/rtl-sdr-blog.git "$B/rtl-sdr-blog"
    git -C "$B/rtl-sdr-blog" checkout -q "$RTLSDR_REV"
fi
# the patches as a set: whenever they (or the commit) change, the checkout is put back to the commit and all of them
# applied in order (one by one, a patch whose lines the next one touches no longer reverses alone)
RTLSDR_SET=$( (echo "$RTLSDR_REV"; cat "$(dirname "$RTLSDR_MK")"/*.patch) | shasum | cut -c1-16)
if [ "$(cat "$B/rtl-sdr-blog/.patched" 2> /dev/null)" != "$RTLSDR_SET" ]; then
    git -C "$B/rtl-sdr-blog" checkout -q "$RTLSDR_REV" -- .
    git -C "$B/rtl-sdr-blog" checkout -q -- .
    for p in "$(dirname "$RTLSDR_MK")"/*.patch; do
        git -C "$B/rtl-sdr-blog" apply "$p"
    done
    echo "$RTLSDR_SET" > "$B/rtl-sdr-blog/.patched"
fi
[ -d "$B/hackrf" ] || git clone -q --depth 1 --branch "$HACKRF_TAG" https://github.com/greatscottgadgets/hackrf.git "$B/hackrf"
[ -d "$B/bladeRF" ] || git clone -q --depth 1 --branch "$BLADERF_TAG" --recurse-submodules --shallow-submodules \
    https://github.com/Nuand/bladeRF.git "$B/bladeRF"
[ -d "$B/dump1090" ] || git clone -q --depth 1 --branch "$DUMP1090_TAG" https://github.com/flightaware/dump1090.git "$B/dump1090"
[ -f "$B/inc/libusb-1.0/libusb.h" ] ||
    curl -sSfL -o "$B/inc/libusb-1.0/libusb.h" "https://raw.githubusercontent.com/libusb/libusb/$LIBUSB_TAG/libusb/libusb.h"

cat > "$B/inc/curses.h" << 'EOF'
/* The curses calls of dump1090-fa's interactive display, for the stubs in nocurses.c: the display is never used on
 * the radio (AIRSPACE runs dump1090 headless), and the two radios' images have different ncurses libraries */
#pragma once
typedef unsigned int chtype;
typedef struct _win_st WINDOW;
extern WINDOW *stdscr;
extern chtype acs_map[];
#define ACS_HLINE (acs_map[(unsigned char)'q'])
WINDOW *initscr(void);
int endwin(void);
int mvprintw(int y, int x, const char *fmt, ...);
int mvaddch(int y, int x, const chtype ch);
int mvhline(int y, int x, chtype ch, int n);
int refresh(void);
int move(int y, int x);
int clear(void);
int clrtobot(void);
int getmaxy(const WINDOW *win);
EOF
cat > "$B/inc/nocurses.c" << 'EOF'
/* dump1090-fa without ncurses: --interactive says so and ends; nothing else calls these */
#include <stdio.h>
#include <stdlib.h>
#include "curses.h"
WINDOW *stdscr;
chtype acs_map[128];
WINDOW *initscr(void) { fputs("dump1090-fa: no interactive display in this build (headless)\n", stderr); exit(1); }
int endwin(void) { return 0; }
int mvprintw(int y, int x, const char *fmt, ...) { (void)y; (void)x; (void)fmt; return 0; }
int mvaddch(int y, int x, const chtype ch) { (void)y; (void)x; (void)ch; return 0; }
int mvhline(int y, int x, chtype ch, int n) { (void)y; (void)x; (void)ch; (void)n; return 0; }
int refresh(void) { return 0; }
int move(int y, int x) { (void)y; (void)x; return 0; }
int clear(void) { return 0; }
int clrtobot(void) { return 0; }
int getmaxy(const WINDOW *win) { (void)win; return 24; }
EOF

CC="arm-linux-gnueabihf-gcc --sysroot=$SR -isystem $SR/usr/include/arm-linux-gnueabihf"
LD="-L$SR/usr/lib/arm-linux-gnueabihf -Wl,-rpath-link,$SR/usr/lib/arm-linux-gnueabihf -Wl,--allow-shlib-undefined"

# librtlsdr and rtl_test
R=$B/rtl-sdr-blog
CF="-O2 -mcpu=cortex-a7 -mfpu=neon-vfpv4 -mfloat-abi=hard -DDETACH_KERNEL_DRIVER -I $R/include -I $B/inc/libusb-1.0"
for f in librtlsdr tuner_e4k tuner_fc0012 tuner_fc0013 tuner_fc2580 tuner_r82xx; do
    $CC $CF -c -o "$B/out/$f.o" "$R/src/$f.c"
done
arm-linux-gnueabihf-ar rcs "$B/out/lib/librtlsdr.a" "$B/out/librtlsdr.o" "$B"/out/tuner_*.o
cp "$R/include/rtl-sdr.h" "$R/include/rtl-sdr_export.h" "$B/out/include/"
$CC $CF -c -o "$B/out/convenience.o" "$R/src/convenience/convenience.c"
$CC $CF -o "$B/out/bin/rtl_test" "$R/src/rtl_test.c" "$B/out/convenience.o" "$B/out/lib/librtlsdr.a" $LD -lusb-1.0 -lpthread -lm
# libhackrf, static
H=$B/hackrf/host/libhackrf/src
$CC $CF -std=gnu11 -I "$H" -c -o "$B/out/hackrf.o" "$H/hackrf.c"     # its own "typedef int bool": not C23
arm-linux-gnueabihf-ar rcs "$B/out/lib/libhackrf.a" "$B/out/hackrf.o"
cp "$H/hackrf.h" "$B/out/include/"
# libbladeRF, shared (its own CMake, cross): libbladeRF.so.2 for /usr/lib on the radio
BL=$B/bladeRF/host
if [ ! -f "$B/bladerf-build/output/libbladeRF.so.2" ]; then
    # the library alone: its tools (bladeRF-cli, bladeRF-update with curl) are not wanted, and have no switch
    sed -i.orig '/^add_subdirectory(utilities)$/d' "$BL/CMakeLists.txt"
    mkdir -p "$B/bladerf-build"
    cmake -S "$BL" -B "$B/bladerf-build" -DCMAKE_TOOLCHAIN_FILE="$TOP/tools/cross_x6200/toolchain.cmake" \
        -DCMAKE_BUILD_TYPE=Release -DBUILD_DOCUMENTATION=OFF -DENABLE_BACKEND_LIBUSB=ON -DENABLE_BACKEND_CYAPI=OFF \
        -DENABLE_BACKEND_DUMMY=OFF -DTEST_LIBBLADERF=OFF -DBUILD_BLADERF_CLI=OFF -DBUILD_BLADERF_UTILITIES=OFF \
        -DENABLE_LIBTECLA=OFF -DINSTALL_UDEV_RULES=OFF -DTREAT_WARNINGS_AS_ERRORS=OFF \
        -DLIBUSB_HEADER_FILE="$B/inc/libusb-1.0/libusb.h" -Dusb_LIBRARY="$SR/usr/lib/arm-linux-gnueabihf/libusb-1.0.so" \
        -DLIBUSB_SKIP_VERSION_CHECK=Yes -DCMAKE_C_FLAGS="-I$B/inc/libusb-1.0 -std=gnu11" > "$B/bladerf-build.log" 2>&1 ||
        { tail -30 "$B/bladerf-build.log"; exit 1; }
    make -C "$B/bladerf-build/libraries/libbladeRF" -j "$(sysctl -n hw.ncpu 2>/dev/null || nproc)" >> "$B/bladerf-build.log" 2>&1 ||
        { tail -30 "$B/bladerf-build.log"; exit 1; }
fi
cp -L "$B/bladerf-build/output/libbladeRF.so.2" "$B/out/lib/libbladeRF.so.2"
# x6x00-rtlspec, the Sentry's VHF/UHF spectrum (tools/rtlspec): librtlsdr and libhackrf in it, libbladeRF opened at
# run time (its header only here)
RS=$TOP/tools/rtlspec
SRCS=()     # tools/rtlspec/daemon_sources, the list the image's package compiles too
while read -r f; do
    case $f in ''|'#'*) ;; *) SRCS+=("$RS/$f") ;; esac
done < "$RS/daemon_sources"
$CC $CF -O3 -DSDR_BLADERF -I "$RS" -I "$H" -I "$BL/libraries/libbladeRF/include" -o "$B/out/bin/x6x00-rtlspec" \
    "${SRCS[@]}" "$B/out/lib/librtlsdr.a" "$B/out/lib/libhackrf.a" $LD -lusb-1.0 -lz -lpthread -lm -ldl
# x6x00-df, the KrakenSDR's direction finder (page I): its own repository, the submodule tools/rtlspec/x6x00-df (fetched
# here when it is empty), compiled from its df_sources; librtlsdr in it
DF=$RS/x6x00-df
[ -f "$DF/df_sources" ] || git -C "$TOP" submodule update --init tools/rtlspec/x6x00-df
DSRCS=()
while read -r f; do
    case $f in ''|'#'*) ;; *) DSRCS+=("$DF/$f") ;; esac
done < "$DF/df_sources"
$CC $CF -O3 -I "$DF" -o "$B/out/bin/x6x00-df" "${DSRCS[@]}" "$B/out/lib/librtlsdr.a" $LD -lusb-1.0 -lpthread -lm

# dump1090-fa: ARCH armv7l picks its NEON DSP flavours for the radio's Cortex-A7
rm -f "$B/dump1090/dump1090"      # linked again: its Makefile does not see librtlsdr.a change
$CC $CF -I "$B/inc" -c -o "$B/out/nocurses.o" "$B/inc/nocurses.c"
arm-linux-gnueabihf-ar rcs "$B/out/lib/libnocurses.a" "$B/out/nocurses.o"
make -C "$B/dump1090" -j "$(sysctl -n hw.ncpu 2>/dev/null || nproc)" dump1090 CC="$CC" UNAME=Linux ARCH=armv7l \
    RTLSDR=yes RTLSDR_PREFIX="$B/out" STATIC=yes BLADERF=no HACKRF=no LIMESDR=no SOAPYSDR=no \
    CPPFLAGS="-I$B/inc -I$B/inc/libusb-1.0" CFLAGS="-O3 -g" LDFLAGS="$LD" LIBS_CURSES="$B/out/lib/libnocurses.a"
# for both radios: no ncurses wanted (their images differ there)
if arm-linux-gnueabihf-readelf -d "$B/dump1090/dump1090" | grep -i 'NEEDED.*curses'; then
    echo "dump1090-fa still wants ncurses"; exit 1
fi
cp "$B/dump1090/dump1090" "$B/out/bin/dump1090-fa"
ls -la "$B/out/bin"
