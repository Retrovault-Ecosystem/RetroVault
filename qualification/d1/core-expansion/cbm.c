/* SPDX-License-Identifier: 0BSD
 * cl65 -t cbm610 -O -o rv-check.prg cbm.c    (or -t cbm510)
 * CBM-II keyboard row 14, bit 5. All I/O is through system bank 15.
 */
#include <cbm.h>
#ifdef __CBM510__
#define PITCH 7493
static const unsigned char colors[] = {1,2,5,6};
static void draw(unsigned char i) {
    pokebsys(0xd820, colors[i]);
    pokebsys(0xd821, colors[i]);
}
#else
#define PITCH 3691
static void rectangle(unsigned int base, unsigned char on) {
    unsigned char x, y;
    for (y = 0; y < 6; y++, base += 80)
        for (x = 0; x < 18; x++)
            pokebsys(base+x, on ? 0xa0 : 0x20);
}
static void draw(unsigned char i) {
    rectangle(0xd000 + 80*4+18, i & 1);
    rectangle(0xd000 + 80*4+44, i & 2);
    rectangle(0xd000 + 80*15+18, 1);
}
#endif
int main(void) {
    static unsigned char i;
    unsigned int j;
    __asm__("sei");
#ifdef __CBM510__
    pokebsys(0xd811, 0);
#else
    for (j=0; j<2000; ++j) pokebsys(0xd000+j, 0x20);
#endif
    for (j=0; j<25; ++j) pokebsys(0xda00+j,0);
    pokebsys(0xda18, 15);
    pokebsys(0xda06, 0xf0);
    pokebsys(0xda00, PITCH & 255);
    pokebsys(0xda01, PITCH >> 8);
    pokebsys(0xda04, 0x11);
    pokebsys(0xdf03,255);
    pokebsys(0xdf04,255);
    pokebsys(0xdf00,255);
    pokebsys(0xdf01,191);
    for (;;) {
        draw(i);
        while (!(peekbsys(0xdf02) & 32)) {}
        while (peekbsys(0xdf02) & 32) {}
        i = (i+1)&3;
    }
}

