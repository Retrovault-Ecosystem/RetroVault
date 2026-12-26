# SPDX-License-Identifier: 0BSD
# RetroVault single-file PS-X diagnostic. No Sony SDK, firmware or disc.
# Run only with a disposable, empty first memory card. This program uses
# sector 64 directly and does not implement a memory card filesystem.
.set noreorder
.set noat
.text
.globl _start
_start:
    .ascii "PS-X EXE"
    .word 0, 0
    .word 0x80010000, 0, 0x80010000, 2048
    .word 0, 0, 0, 0
    .word 0x801fff00, 0
    .org 2048
entry:
    lui $s0, 0xbf80
    lui $s1, 0x8002
    sw $zero, 0x1814($s0)
    li $t0, 0x08000001       # 320 by 240, NTSC, 15-bit
    sw $t0, 0x1814($s0)
    li $t0, 0x05000000
    sw $t0, 0x1814($s0)
    li $t0, 0x06c60260
    sw $t0, 0x1814($s0)
    li $t0, 0x07040010
    sw $t0, 0x1814($s0)
    li $t0, 0x03000000
    sw $t0, 0x1814($s0)

    # Loop a single 28-sample ADPCM sine block at about 440 Hz.
    li $t0, 0xc010
    sh $t0, 0x1daa($s0)
    li $t0, 4
    sh $t0, 0x1dac($s0)
    li $t0, 0x220
    sh $t0, 0x1da6($s0)
    sh $t0, 0x1c06($s0)
    sh $t0, 0x1c0e($s0)
    .irp sample,0x0700,0x4310,0x6655,0x4556,0xf013,0xbbcd,0xbaaa,0xfdcb
        li $t0,\sample
        sh $t0,0x1da8($s0)
    .endr
    li $t0, 0x3fff
    sh $t0, 0x1d80($s0)
    sh $t0, 0x1d82($s0)
    li $t0, 0x1500
    sh $t0, 0x1c00($s0)
    sh $t0, 0x1c02($s0)
    li $t0, 1144
    sh $t0, 0x1c04($s0)
    li $t0, 15
    sh $t0, 0x1c08($s0)
    sh $zero, 0x1c0a($s0)
    li $t0, 0xc000
    sh $t0, 0x1daa($s0)
    li $t0, 1
    sh $t0, 0x1d88($s0)

    li $a0, 0x20000000
    addiu $a1,$s1,128
    li $t1, 0x15              # PAD_init
    li $t0, 0xb0
    jalr $t0
    nop
    move $a0, $zero
    li $a1, 64
    move $a2, $s1
    li $t1, 0x4f              # Read sector
    li $t0, 0xb0
    jalr $t0
    nop
    li $s2,0x60                # Arm each key after seeing it released
    move $s3,$zero
    li $s4,0xfe015652
frame:
    lhu $t0,128($s1)
    nop
    nor $t0,$t0,$zero
    andi $t0,$t0,0x60
    xor $t1,$t0,$s2
    and $t1,$t1,$t0
    move $s2,$t0
    andi $t0,$t1,0x40          # Cross
    beqz $t0,check_save
    nop
    addiu $s3,$s3,1
    andi $s3,$s3,3
check_save:
    andi $t0,$t1,0x20          # Circle
    beqz $t0,draw
    nop
    sw $s4,0($s1)
    move $a0,$zero
    li $a1,64
    move $a2,$s1
    li $t1,0x4e
    li $t0,0xb0
    jalr $t0
    nop
draw:
    li $t0,0x007800a0          # 160 by 120
    li $t1,0x020000ff
    sw $t1,0x1810($s0)
    sw $zero,0x1810($s0)
    sw $t0,0x1810($s0)
    li $t1,0x0200ff00
    sw $t1,0x1810($s0)
    li $t2,160
    sw $t2,0x1810($s0)
    sw $t0,0x1810($s0)
    andi $t2,$s3,1
    sll $t2,$t2,8
    srl $t3,$s3,1
    or $t3,$t3,$t2
    li $t2,255
    multu $t2,$t3
    lui $t1,0x02ff
    mflo $t3
    or $t1,$t1,$t3
    sw $t1,0x1810($s0)
    lui $t2,0x78
    sw $t2,0x1810($s0)
    sw $t0,0x1810($s0)
    lw $t2,0($s1)
    li $t1,0x0200ff00
    beq $t2,$s4,saved
    nop
    ori $t1,$t1,0xff
saved:
    sw $t1,0x1810($s0)
    sw $t0,0x1810($s0)
    sw $t0,0x1810($s0)
    li $t3,60000
rest:
    addiu $t3,$t3,-1
    bnez $t3,rest
    nop
    b frame
    nop
    .org 4096
