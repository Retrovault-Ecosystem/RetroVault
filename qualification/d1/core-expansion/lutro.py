"""0BSD diagnostic for a single pad and length-aware state transfer."""
import io
import math
import struct
import sys
import wave
from zipfile import ZipFile, ZipInfo


PROGRAM = rb"""
local step, prev = 0, false
local colors = {{255,0,0},{0,255,0},{0,0,255},{255,255,0}}
local source
function lutro.conf(t)
  t.width = 320
  t.height = 240
end
function lutro.load()
  assert(io == nil and os == nil and package.loadlib == nil and dofile == nil)
  assert(debug.getregistry == nil and lutro.filesystem.write == nil)
  source = lutro.audio.newSource("tone.wav", "static")
  source:setLooping(true)
  source:play()
end
function lutro.update(dt)
  local down = lutro.joystick.isDown(1, 1)
  if down and not prev then step = (step + 1) % 4 end
  prev = down
end
function lutro.draw()
  local g = lutro.graphics
  local c = colors[step+1]
  g.setColor(c[1],c[2],c[3],255)
  g.rectangle("fill",0,0,320,240)
end
function lutro.serializeSize() return 16 end
function lutro.serialize(size)
  assert(size==16)
  return "RV"..string.char(0,step)
end
function lutro.unserialize(data, size)
  if size~=16 or #data~=4 or data:sub(1,3)~="RV"..string.char(0) then return false end
  step = data:byte(4)
  return step<4
end
"""


def write(path):
    audio = io.BytesIO()
    with wave.open(audio, 'wb') as stream:
        stream.setparams((2, 2, 44100, 0, 'NONE', 'not compressed'))
        stream.writeframes(b''.join(
            struct.pack('<h', round(4500*math.sin(2*math.pi*440*i/44100))) * 2
            for i in range(44100)))
    with ZipFile(path, 'x') as bundle:
        bundle.writestr(ZipInfo('main.lua'), PROGRAM)
        bundle.writestr(ZipInfo('tone.wav'), audio.getvalue())


if __name__ == '__main__':
    write(sys.argv[1])
