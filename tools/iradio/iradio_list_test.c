/*
 *  SPDX-License-Identifier: LGPL-2.1-or-later
 *
 *  Host test of the Internet radio's station lines (src/iradio_list.c): the lines rootfs/usr/sbin/x6100-iradio
 *  prints and the favourites file, as the window reads them; which stations play with ffmpeg on the image and
 *  without; the list's second column; the favourites written and read back, a long line and junk skipped; the country
 *  chosen written and read back, and read as v0.3.13 wrote it (#316).
 *
 *  Copyright (c) 2026 Joeri Van Dooren ON6URE / Guru-RF
 */
#include "iradio_list.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static int fails, checks;

#define CHECK(cond)                                                       \
    do {                                                                  \
        checks++;                                                         \
        if (!(cond)) {                                                    \
            fails++;                                                      \
            fprintf(stderr, "%s:%d: FAIL %s\n", __FILE__, __LINE__, #cond); \
        }                                                                 \
    } while (0)

#define STREQ(a, b)                                                                      \
    do {                                                                                 \
        checks++;                                                                        \
        if (strcmp((a), (b))) {                                                          \
            fails++;                                                                     \
            fprintf(stderr, "%s:%d: FAIL \"%s\" != \"%s\"\n", __FILE__, __LINE__, (a), (b)); \
        }                                                                                \
    } while (0)

static bool parse(const char *text, iradio_station_t *s) {
    char line[1024];

    snprintf(line, sizeof(line), "%s", text);
    return iradio_parse_station(line, s);
}

static void test_stations(void) {
    iradio_station_t s;
    char             info[48];

    /* A line of the helper's */
    CHECK(parse("Radio Example One\thttp://stream.example.org/one.mp3\tMP3\t128\tBE\t"
                "96062a7b-0601-11e8-ae97-52543be04c81\n", &s));
    STREQ(s.name, "Radio Example One");
    STREQ(s.url, "http://stream.example.org/one.mp3");
    STREQ(s.codec, "MP3");
    STREQ(s.kbps, "128");
    STREQ(s.cc, "BE");
    STREQ(s.uuid, "96062a7b-0601-11e8-ae97-52543be04c81");
    CHECK(iradio_playable(&s, false));
    iradio_info(&s, false, info, sizeof(info), "not playable");
    STREQ(info, "MP3 128k BE");

    /* The web page's line: lower case, CR LF, no uuid; a bad kbps and country dropped */
    CHECK(parse("Jazz\thttps://edge.example.net/jazz\taac+\t12x\tbel\r\n", &s));
    STREQ(s.codec, "AAC+");
    STREQ(s.kbps, "");
    STREQ(s.cc, "");
    STREQ(s.uuid, "");
    CHECK(!iradio_playable(&s, false));
    CHECK(iradio_playable(&s, true));
    iradio_info(&s, false, info, sizeof(info), "not playable");
    STREQ(info, "AAC+ not playable");
    iradio_info(&s, true, info, sizeof(info), "not playable");
    STREQ(info, "AAC+");

    /* An address typed in: name and address only, its codec not known, so it is tried */
    CHECK(parse("stream.example.org\thttp://stream.example.org:8000/live", &s));
    STREQ(s.codec, "");
    CHECK(iradio_playable(&s, false));
    iradio_info(&s, false, info, sizeof(info), "not playable");
    STREQ(info, "");

    /* Refused: no name, no http(s), a space or a quote in the address, one field, an address too long */
    CHECK(!parse("\thttp://x/", &s));
    CHECK(!parse("Name\tftp://x/s.mp3", &s));
    CHECK(!parse("Name\thttp://x/a b", &s));
    CHECK(!parse("Name\thttp://x/a\"b", &s));
    CHECK(!parse("Name only", &s));
    char longline[600];
    snprintf(longline, sizeof(longline), "Long\thttp://x/%0300d", 0);
    CHECK(!parse(longline, &s));

    /* A long name cut on a whole character: 70 bytes of two-byte letters into 63 */
    char name[200] = "";
    for (int i = 0; i < 35; i++) strcat(name, "\xc3\xa9");
    char line[300];
    snprintf(line, sizeof(line), "%s\thttp://x/", name);
    CHECK(parse(line, &s));
    CHECK(strlen(s.name) == 62);
    CHECK(((unsigned char)s.name[61] & 0xc0) == 0x80);  /* ends on the second byte of a letter */

    /* A codec too long for its field is cut, an odd uuid dropped */
    CHECK(parse("N\thttp://x/\tVERYLONGCODEC\t64\tUY\tnot-a-uuid", &s));
    STREQ(s.codec, "VERYLONG");
    STREQ(s.cc, "UY");
    STREQ(s.uuid, "");
}

static void test_countries(void) {
    iradio_country_t c;
    char             line[200];

    snprintf(line, sizeof(line), "Belgium\tBE\t412\n");
    CHECK(iradio_parse_country(line, &c));
    STREQ(c.name, "Belgium");
    STREQ(c.cc, "BE");
    CHECK(c.stations == 412);
    snprintf(line, sizeof(line), "Number#Sign\tNS");
    CHECK(iradio_parse_country(line, &c));
    STREQ(c.name, "Number Sign");
    CHECK(c.stations == 0);
    snprintf(line, sizeof(line), "Lower\tbe\t3");
    CHECK(!iradio_parse_country(line, &c));
    snprintf(line, sizeof(line), "Three\tBEL\t3");
    CHECK(!iradio_parse_country(line, &c));
    snprintf(line, sizeof(line), "error no answer from radio-browser.info");
    CHECK(!iradio_parse_country(line, &c));
}

static void test_file(void) {
    char dir[] = "/tmp/iradio-test-XXXXXX";
    char path[200], tmp[300];

    if (!mkdtemp(dir)) {
        perror("mkdtemp");
        exit(2);
    }
    snprintf(path, sizeof(path), "%s/iradio/favorites.tsv", dir);   /* the folder made by the save */

    iradio_station_t list[3], back[10];
    CHECK(parse("One\thttp://one.example.org/\tMP3\t128\tBE\t96062a7b-0601-11e8-ae97-52543be04c81", &list[0]));
    CHECK(parse("Two\thttps://two.example.org/s\tOGG\t\t\t", &list[1]));
    CHECK(parse("Three\thttp://three.example.org:8000/", &list[2]));
    CHECK(iradio_save(path, list, 3));
    CHECK(iradio_load(path, back, 10) == 3);
    CHECK(!memcmp(list, back, sizeof(list)));
    CHECK(iradio_find(back, 3, "https://two.example.org/s") == 1);
    CHECK(iradio_find(back, 3, "https://two.example.org/") == -1);
    CHECK(iradio_load(path, back, 2) == 2);     /* at most max */
    snprintf(tmp, sizeof(tmp), "%s.tmp", path);
    CHECK(access(tmp, F_OK) != 0);              /* put in place, nothing left over */

    /* A file written by hand: a line too long for the reader and junk are skipped, the others read */
    FILE *f = fopen(path, "w");
    fprintf(f, "Before\thttp://a.example.org/\n");
    fprintf(f, "Long\thttp://b.example.org/");
    for (int i = 0; i < 700; i++) fputc('x', f);
    fprintf(f, "\njunk line\n\nAfter\thttp://c.example.org/\tAAC\t64\tUY");     /* the last without a line end */
    fclose(f);
    CHECK(iradio_load(path, back, 10) == 2);
    STREQ(back[0].name, "Before");
    STREQ(back[1].name, "After");
    STREQ(back[1].cc, "UY");

    /* None saved: an empty file, read as no favourites */
    CHECK(iradio_save(path, list, 0));
    CHECK(iradio_load(path, back, 10) == 0);
    unlink(path);
    CHECK(iradio_load(path, back, 10) == 0);    /* no file */

    snprintf(tmp, sizeof(tmp), "%s/iradio", dir);
    rmdir(tmp);
    rmdir(dir);
}

static void write_text(const char *path, const char *text) {
    FILE *f = fopen(path, "w");

    if (!f) {
        perror(path);
        exit(2);
    }
    fputs(text, f);
    fclose(f);
}

static void read_text(const char *path, char *buf, size_t size) {
    FILE  *f = fopen(path, "r");
    size_t n = f ? fread(buf, 1, size - 1, f) : 0;

    buf[n] = 0;
    if (f) fclose(f);
}

static void test_country_file(void) {
    char             dir[] = "/tmp/iradio-test-XXXXXX";
    char             path[200], tmp[300], text[100];
    iradio_country_t c = {.name = "Netherlands", .cc = "NL", .stations = 423}, back;

    if (!mkdtemp(dir)) {
        perror("mkdtemp");
        exit(2);
    }
    snprintf(path, sizeof(path), "%s/iradio/country", dir);     /* the folder made by the save */

    /* None chosen yet: no file */
    CHECK(!iradio_load_country(path, &back));

    /* Written as a line of the countries, read back: what the window starts with after a restart */
    CHECK(iradio_save_country(path, &c));
    read_text(path, text, sizeof(text));
    STREQ(text, "Netherlands\tNL\n");
    snprintf(tmp, sizeof(tmp), "%s.tmp", path);
    CHECK(access(tmp, F_OK) != 0);
    memset(&back, 0, sizeof(back));
    CHECK(iradio_load_country(path, &back));
    STREQ(back.name, "Netherlands");
    STREQ(back.cc, "NL");

    /* As v0.3.13 wrote it, the code first: read too (it was never read back then, the country forgotten) */
    write_text(path, "BE\tBelgium\n");
    memset(&back, 0, sizeof(back));
    CHECK(iradio_load_country(path, &back));
    STREQ(back.name, "Belgium");
    STREQ(back.cc, "BE");
    write_text(path, "Bosnia and Herzegovina\tBA\r\n");     /* restored from a Backup made on a PC: CR LF */
    CHECK(iradio_load_country(path, &back));
    STREQ(back.cc, "BA");

    /* The next choice overwrites the old line */
    CHECK(iradio_save_country(path, &c));
    read_text(path, text, sizeof(text));
    STREQ(text, "Netherlands\tNL\n");

    /* No country in it: empty, a code alone, a lower-case or three-letter code, junk */
    const char *bad[] = {"", "\n", "BE\n", "be\tBelgium\n", "Belgium\tbe\n", "BEL\tBelgium\n", "junk line\n"};
    for (size_t i = 0; i < sizeof(bad) / sizeof(bad[0]); i++) {
        write_text(path, bad[i]);
        CHECK(!iradio_load_country(path, &back));
    }

    unlink(path);
    snprintf(tmp, sizeof(tmp), "%s/iradio", dir);
    rmdir(tmp);
    rmdir(dir);
}

/* iradio_plain: what the window's ASCII font can draw */
static void test_plain(void) {
    char b[64];

    iradio_plain(b, sizeof(b), "R\xc3\xa1" "dio Comercial", "http://x.example/a");
    STREQ(b, "Radio Comercial");
    iradio_plain(b, sizeof(b), "\xc5\x81\xc3\xb3" "d\xc5\xba \xc3\x96sterreich \xc3\x86\xc3\x9f \xc5\x92", NULL);
    STREQ(b, "Lodz Osterreich AEss OE");
    iradio_plain(b, sizeof(b), "Rock \xe2\x80\x93 the \xe2\x80\x9c" "80s\xe2\x80\x9d \xe2\x80\x99n\xe2\x80\xa6", NULL);
    STREQ(b, "Rock - the \"80s\" 'n...");
    /* another script: the host stands in, after what was kept */
    iradio_plain(b, sizeof(b), "\xd8\xb1\xd8\xa7\xd8\xaf\xdb\x8c\xd9\x88 \xd8\xaa\xd9\x84\xd9\x88\xdb\x8c\xd8\xb2\xdb\x8c\xd9\x88\xd9\x86",
                 "https://www.rta.example:8000/live.mp3");
    STREQ(b, "rta.example");
    iradio_plain(b, sizeof(b), "\xd0\xa0\xd0\xb0\xd0\xb4\xd0\xb8\xd0\xbe \xd0\xa0\xd0\xb5\xd1\x82\xd1\x80\xd0\xbe FM",
                 "http://retro.example/fm");
    STREQ(b, "FM (retro.example)");
    /* a few emoji in a Latin name: kept as the name */
    iradio_plain(b, sizeof(b), "\xf0\x9f\x8e\xb5 Jazz Radio \xf0\x9f\x8e\xb7", "http://jazz.example/");
    STREQ(b, "Jazz Radio");
    /* a song's title: no host */
    iradio_plain(b, sizeof(b), "\xe0\xb0\xa4\xe0\xb1\x86\xe0\xb0\xb2\xe0\xb1\x81\xe0\xb0\x97\xe0\xb1\x81", NULL);
    STREQ(b, "");
    /* a broken byte, a cut character, a short buffer */
    iradio_plain(b, sizeof(b), "A\xff B\xc3", NULL);
    STREQ(b, "A B");
    iradio_plain(b, 6, "Caf\xc3\xa9 Bleu", NULL);
    STREQ(b, "Cafe");
}

int main(void) {
    test_plain();
    test_stations();
    test_countries();
    test_file();
    test_country_file();
    printf("iradio_list: %d checks, %d failed\n", checks, fails);
    return fails ? 1 : 0;
}
