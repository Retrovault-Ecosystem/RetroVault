pico-8 cartridge // http://www.pico-8.com
version 42
__lua__
-- RetroVault 0BSD input, tone, cartridge save and volatile state check
function _init()
 cartdata("rv")
 stage=0
 palette={1,12,14,7}
 sfx(0,0)
end
function _update60()
 if btn(4) and not held then stage=(stage+1)%4 end
 held=btn(4)
 if btn(5) then
  poke(0x5e00,82)
  poke(0x5e01,86)
  poke(0x5e02,1)
  poke(0x5e03,254)
 end
end
function _draw()
 rectfill(0,0,63,63,8)
 rectfill(64,0,127,63,11)
 rectfill(0,64,63,127,palette[stage+1])
 local saved=peek(0x5e00)==82 and peek(0x5e01)==86 and peek(0x5e02)==1 and peek(0x5e03)==254
 rectfill(64,64,127,127,saved and 11 or 10)
end
__sfx__
000800202103021030210302103021030210302103021030210302103021030210302103021030210302103021030210302103021030210302103021030210302103021030210302103021030210302103021030
