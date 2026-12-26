# SPDX-License-Identifier: 0BSD
# RetroVault MIPS III controller, sound and SRAM check. This homebrew
# lives entirely in the initial 4032 bytes of DMEM. No retail boot code.
.set noreorder
.set noat
.text
.globl _start
_start:
  .word 0x80371240,0x0000000f,0x80000400,0
  .word 0,0,0,0
  .ascii "RETROVAULT PAD TEST "
  .word 0
  .word 0x0000004e,0x45444530   # Advanced homebrew header. SRAM 32 KiB
entry:
  mtc0 $zero,$12
  lui $s0,0xa440               # video
  lui $s1,0xa450               # audio
  lui $s2,0xa480               # serial
  lui $s7,0xa460               # cartridge
  move $s3,$zero               # last button word
  move $s4,$zero               # volatile count
  move $s5,$zero               # persistent flag
  move $s6,$zero               # current analog direction
  # Copy eight bytes of cartridge SRAM into RDRAM.
  li $t0,0x1000
  sw $t0,0($s7)
  lui $t0,0x0800
  sw $t0,4($s7)
  li $t0,7
  sw $t0,12($s7)
  bal wait_pi
  nop
  lui $t0,0xa000
  lw $t1,0x1000($t0)
  li $t2,0xfe015652
  xor $t1,$t1,$t2
  sltiu $s5,$t1,1

  # One stereo triangle, 72 samples per cycle, 8 cycles per buffer.
  # With NTSC clock / 1537 this gives approximately 440 Hz.
  li $t0,0xa0002000
  li $t1,16
  li $t2,-4608
  li $t3,256
1:
  li $t4,36
2:
  sh $t2,0($t0)
  sh $t2,2($t0)
  addiu $t0,$t0,4
  addiu $t4,$t4,-1
  bnez $t4,2b
  addu $t2,$t2,$t3
  addiu $t1,$t1,-1
  bnez $t1,1b
  subu $t3,$zero,$t3
  li $t0,1536
  sw $t0,16($s1)
  li $t0,15
  sw $t0,20($s1)
  li $t0,1
  sw $t0,8($s1)

  # 320x240 RGBA5551, non-interlaced NTSC.
  li $t0,320
  sw $t0,8($s0)
  li $t0,2
  sw $t0,12($s0)
  li $t0,0x03e52239
  sw $t0,20($s0)
  li $t0,525
  sw $t0,24($s0)
  li $t0,0xc15
  sw $t0,28($s0)
  li $t0,0x0c150c15
  sw $t0,32($s0)
  li $t0,0x006c02ec
  sw $t0,36($s0)
  li $t0,0x002501ff
  sw $t0,40($s0)
  li $t0,0x000e0204
  sw $t0,44($s0)
  li $t0,0x200
  sw $t0,48($s0)
  li $t0,0x400
  sw $t0,52($s0)
  li $t0,0x00100000
  sw $t0,4($s0)
  li $t0,0x3202
  sw $t0,0($s0)
  bal refresh
  nop

next:
  bal audio
  nop
  lw $t0,16($s0)
  nop
  sltiu $t1,$t0,72
  beqz $t1,next
  nop
  # PIF read controller 1. DMA both ways, never request a second transfer
  # before the serial interface has completed the first.
  lui $t0,0xa000
  li $t1,0xff010401
  sw $t1,0x4000($t0)
  sw $zero,0x4004($t0)
  lui $t1,0xfe00
  sw $t1,0x4008($t0)
  li $t1,1
  sw $t1,0x403c($t0)
  li $t1,0x4000
  sw $t1,0($s2)
  li $t1,0x1fc007c0
  sw $t1,16($s2)
  bal wait_si
  nop
  li $t1,0x4000
  sw $t1,0($s2)
  li $t1,0x1fc007c0
  sw $t1,4($s2)
  bal wait_si
  nop
  lui $t0,0xa000
  lw $t1,0x4004($t0)
  nop
  xor $t3,$s3,$t1
  and $t3,$t3,$t1              # rising edges only
  move $s3,$t1
  srl $t4,$t3,30
  andi $t5,$t4,1              # B increments the volatile count
  addu $s4,$s4,$t5
  andi $s4,$s4,3
  sll $t2,$t1,16
  sra $t2,$t2,24
  slti $t2,$t2,28             # analog right lights the first tile
  xori $t2,$t2,1
  xor $t3,$s6,$t2
  move $s6,$t2
  or $t3,$t3,$t4
  beqz $t3,idle
  andi $t4,$t4,2
  beqz $t4,draw                # A commits SRAM
  nop
  li $t1,0xfe015652
  sw $t1,0x1000($t0)
  sw $zero,0x1004($t0)
  li $t0,0x1000
  sw $t0,0($s7)
  lui $t0,0x0800
  sw $t0,4($s7)
  li $t0,7
  sw $t0,8($s7)
  bal wait_pi
  nop
  li $s5,1
draw:
  bal refresh
  nop
idle:
  bal audio
  nop
  lw $t0,16($s0)
  nop
  sltiu $t1,$t0,348
  bnez $t1,idle
  nop
  b next
  nop

wait_pi:
  lw $t0,16($s7)
  nop
  andi $t0,$t0,3
  bnez $t0,wait_pi
  nop
  jr $ra
  nop
wait_si:
  lw $t0,24($s2)
  nop
  andi $t0,$t0,3
  bnez $t0,wait_si
  nop
  jr $ra
  nop
audio:
  lw $t0,12($s1)
  nop
  bltz $t0,3f
  nop
  li $t0,0x2000
  sw $t0,0($s1)
  li $t0,2304
  sw $t0,4($s1)
3:
  jr $ra
  nop
refresh:
  move $t8,$ra
  lui $t0,0xa010
  li $t2,0xf801f801            # red or white
  beqz $s6,4f
  nop
  li $t2,-1
4:
  li $t3,0x07c107c1            # green
  bal half
  nop
  li $t2,0x003f003f            # blue, cyan, magenta, white
  andi $t4,$s4,1
  beqz $t4,5f
  nop
  li $t4,0x07c007c0
  or $t2,$t2,$t4
5:
  andi $t4,$s4,2
  beqz $t4,6f
  nop
  li $t4,0xf800f800
  or $t2,$t2,$t4
6:
  li $t3,0x07c107c1
  bnez $s5,half
  move $ra,$t8
  li $t3,0xffc1ffc1           # yellow before SRAM is present
half:
  li $t1,120
7:
  li $t4,80
8:
  sw $t2,0($t0)
  sw $t3,320($t0)
  addiu $t4,$t4,-1
  bnez $t4,8b
  addiu $t0,$t0,4
  addiu $t1,$t1,-1
  bnez $t1,7b
  addiu $t0,$t0,320
  jr $ra
  nop
  .org 0x100000,0
