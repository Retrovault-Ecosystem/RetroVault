/* SPDX-License-Identifier: 0BSD */
/* NTSC Sega Genesis battery-save and save-state diagnostic. */
        .text
        .org    0x200
reset:
        .short  0x46fc,0x2700         /* MOVE.W #0x2700, SR. */
        move.l #0x00a10000,%a3          /* I/O register base */
        move.l #0x00c00000,%a2          /* VDP data port */
        move.l #0x00c00004,%a1          /* VDP control port */
        move.b  (1,%a3),%d0
        and.b  #0x0f,%d0
        beq   tmss_ready
        move.l  #0x53454741,(0x4000,%a3) /* Initialize TMSS where present. */
tmss_ready:
        move.w  (%a1),%d0               /* Clear partial control write. */
        lea     (vdp_regs,%pc),%a0
        move.w  #19,%d1
write_regs:
        move.w  (%a0)+,(%a1)
        sub.w  #1,%d1
        bne   write_regs

        move.l  #0xc0000000,(%a1)      /* CRAM: black, red, green, blue, yellow. */
        lea     (colors,%pc),%a0
        move.w  #5,%d1
write_colors:
        move.w  (%a0)+,(%a2)
        sub.w  #1,%d1
        bne   write_colors

        move.l  #0x40000000,(%a1)      /* VRAM 0x0000: five solid 4bpp tiles. */
        lea     (patterns,%pc),%a0
        move.w  #80,%d1
write_patterns:
        move.w  (%a0)+,(%a2)
        sub.w  #1,%d1
        bne   write_patterns

        move.l  #0x40000003,(%a1)      /* VRAM 0xc000: plane A names. */
        lea     (names,%pc),%a0
        move.w  #1024,%d1
write_names:
        move.w  (%a0)+,(%a2)
        sub.w  #1,%d1
        bne   write_names

        move.l  #0x60000003,(%a1)      /* VRAM 0xe000: blank plane B. */
        move.w  #1024,%d1
clear_plane:
        move.w  #0,(%a2)
        sub.w  #1,%d1
        bne   clear_plane
        move.l  #0x70000003,(%a1)      /* VRAM 0xf000: sprite list terminator. */
        move.l  #0,(%a2)
        move.l  #0,(%a2)
        move.l  #0x7c000003,(%a1)      /* VRAM 0xfc00: both H-scroll values zero. */
        move.l  #0,(%a2)
        move.l  #0x40000010,(%a1)      /* VSRAM: both V-scroll values zero. */
        move.l  #0,(%a2)

        move.b  #0x40,(9,%a3)          /* Pad 1: TH output, all input pins remain inputs. */
        move.b  #0x40,(3,%a3)          /* TH high exposes standard pad B and C. */
        move.b  #0x9f,(17,%a2)         /* Mute all four PSG channels first. */
        move.b  #0xbf,(17,%a2)
        move.b  #0xdf,(17,%a2)
        move.b  #0xff,(17,%a2)
        move.b  #0x8e,(17,%a2)         /* Channel 0 period 0x0fe, attenuation 4. */
        move.b  #0x0f,(17,%a2)
        move.b  #0x94,(17,%a2)
        move.w  #0x8144,(%a1)         /* Display on, mode 5, 224 lines. */
        moveq   #0x30,%d4              /* Last pad sample, B and C released. */
        moveq   #0,%d5                 /* Volatile count, restored by a save state. */
        move.l  #0x00200000,%a4        /* Battery-backed cartridge RAM. */

wait_active:
        move.w  (%a1),%d0
        and.w   #0x0008,%d0
        bne     wait_active
wait_vblank:
        move.w  (%a1),%d0
        and.w   #0x0008,%d0
        beq     wait_vblank
        move.b  (3,%a3),%d2
        and.b   #0x30,%d2
        move.b  %d4,%d0
        and.b   #0x10,%d0
        beq     check_commit
        move.b  %d2,%d0
        and.b   #0x10,%d0
        bne     check_commit
        add.w   #1,%d5                /* B press advances once per rising edge. */
        and.w   #3,%d5
check_commit:
        move.b  %d4,%d0
        and.b   #0x20,%d0
        beq     read_checkpoint
        move.b  %d2,%d0
        and.b   #0x20,%d0
        bne     read_checkpoint
write_checkpoint:
        move.w  #0xffff,(%a4)         /* C press invalidates the old magic first. */
        move.w  %d5,(2,%a4)
        move.w  #0x00ff,%d3
        sub.w   %d5,%d3
        move.w  %d3,(4,%a4)
        move.w  #0x5256,(%a4)         /* Commit magic after the count and complement. */
read_checkpoint:
        move.b  %d2,%d4
        moveq   #0,%d6                /* Palette index zero is an invalid save. */
        move.w  (%a4),%d0
        move.w  #0x5256,%d3
        cmp.w   %d3,%d0
        bne     paint
        move.w  (2,%a4),%d1
        moveq   #4,%d0
        cmp.w   %d0,%d1
        bcc     paint
        move.w  #0x00ff,%d3
        sub.w   %d1,%d3
        move.w  (4,%a4),%d0
        cmp.w   %d3,%d0
        bne     paint
        move.w  %d1,%d6
        add.w   #1,%d6
paint:
        move.l  #0xc0060000,(%a1)     /* CRAM color 3, lower-left volatile count. */
        lea     (volatile_colors,%pc),%a0
        move.w  %d5,%d7
        jsr     (write_marker,%pc)
        move.l  #0xc0080000,(%a1)     /* CRAM color 4, lower-right saved count. */
        lea     (saved_colors,%pc),%a0
        move.w  %d6,%d7
        jsr     (write_marker,%pc)
        bra     wait_active

write_marker:
        move.w  %d7,%d7
        beq     marker_ready
        move.w  (%a0)+,%d0
        sub.w   #1,%d7
        bra     write_marker
marker_ready:
        move.w  (%a0),(%a2)
        rts

        .org    0x400
unexpected_exception:
        move.l  #0x00c00000,%a2
        move.l  #0x00c00004,%a1
        move.w  (%a1),%d0
        move.w  #0x8104,(%a1)
        move.b  #0x9f,(17,%a2)
stop_after_exception:
        bra     stop_after_exception

        .balign 2
vdp_regs:
        .short   0x8004,0x8104,0x8230,0x8300,0x8407,0x8578,0x8600,0x8700
        .short   0x8800,0x8900,0x8a00,0x8b00,0x8c00,0x8d3f,0x8e00,0x8f02
        .short   0x9000,0x9100,0x9200
colors:
        .short   0x0000,0x000e,0x00e0,0x0e00,0x00ee
volatile_colors:
        .short   0x0e00,0x0ee0,0x0e0e,0x0eee  /* Blue, cyan, magenta, white. */
saved_colors:
        .short   0x00ee,0x000e,0x00e0,0x0e00,0x0eee  /* Invalid, then 0 through 3. */
patterns:
        .rept   16
        .short   0
        .endr
        .rept   16
        .short   0x1111
        .endr
        .rept   16
        .short   0x2222
        .endr
        .rept   16
        .short   0x3333
        .endr
        .rept   16
        .short   0x4444
        .endr
names:
        .rept   14
        .rept   16
        .short   1
        .endr
        .rept   16
        .short   2
        .endr
        .endr
        .rept   14
        .rept   16
        .short   3
        .endr
        .rept   16
        .short   4
        .endr
        .endr
        .rept   128
        .short   0
        .endr
