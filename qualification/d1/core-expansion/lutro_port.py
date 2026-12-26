"""Build the offline, single-pad Lutro profile with bounded state callbacks.

Only text games with the engine's three optional state methods are eligible.
The read-only content mount, worker restrictions and execution budget remain
mandatory even with these reductions to the Lua standard library.
"""

# The game owns its serialization. The frontend needs the exact returned
# string length, including embedded zero bytes. Never copy an unbounded Lua
# string into the state buffer or read beyond a malformed state.
_STATE = r"""
static size_t rv_size;

static bool rv_method(const char *name)
{
   lua_getglobal(L, "lutro");
   if (!lua_istable(L, -1)) return false;
   lua_pushstring(L, name);
   lua_rawget(L, -2);
   return lua_isfunction(L, -1);
}

size_t lutro_serialize_size(void)
{
   int top = lua_gettop(L);
   size_t size = 0;
   if (rv_method("serialize") && rv_method("unserialize") &&
       rv_method("serializeSize") && lua_pcall(L, 0, 1, 0) == 0 &&
       lua_type(L, -1) == LUA_TNUMBER) {
      double n = lua_tonumber(L, -1);
      if (n >= 1 && n <= 1048576 && n == (size_t)n)
         size = (size_t)n + 4;
   }
   lua_settop(L, top);
   if (!rv_size) rv_size = size;
   return size == rv_size ? size : 0;
}

bool lutro_serialize(void *target, size_t size)
{
   int top = lua_gettop(L);
   bool valid = false;
   if (target && size > 4 && size == lutro_serialize_size() &&
       rv_method("serialize")) {
      lua_pushnumber(L, size - 4);
      if (lua_pcall(L, 1, 1, 0) == 0 && lua_type(L, -1) == LUA_TSTRING) {
         size_t n = 0;
         const char *bytes = lua_tolstring(L, -1, &n);
         if (bytes && n && n <= size - 4) {
            unsigned char *out = (unsigned char *)target;
            memset(out, 0, size);
            for (int i = 0; i < 4; ++i) out[i] = (n >> (8*i)) & 255;
            memcpy(out + 4, bytes, n);
            valid = true;
         }
      }
   }
   lua_settop(L, top);
   return valid;
}

bool lutro_unserialize(const void *source, size_t size)
{
   int top = lua_gettop(L);
   const unsigned char *in = (const unsigned char *)source;
   size_t n = 0;
   bool valid = false;
   if (!in || size <= 4 || size != lutro_serialize_size()) return false;
   for (int i = 0; i < 4; ++i) n |= ((size_t)in[i]) << (8*i);
   if (!n || n > size - 4) return false;
   for (size_t i = 4 + n; i < size; ++i) if (in[i]) return false;
   if (rv_method("unserialize")) {
      lua_pushlstring(L, (const char *)in + 4, n);
      lua_pushnumber(L, size - 4);
      valid = lua_pcall(L, 2, 1, 0) == 0 &&
              (lua_isnil(L, -1) || lua_toboolean(L, -1));
   }
   lua_settop(L, top);
   return valid;
}

"""

_PAD = r"""
static int16_t rv_pad(unsigned port, unsigned device, unsigned index, unsigned id)
{
   if (port != 0 || device != RETRO_DEVICE_JOYPAD || index || id >= 16) return 0;
   return input_state_cb(port, device, index, id);
}
"""


def prepare(root, substitute):
    def edit(path, old, new=''):
        substitute(path, old.encode(), new.encode())

    def section(path, begin, end, new=''):
        text = (root/path).read_text()
        start = text.index(begin)
        edit(path, text[start:text.index(end, start)], new)

    lua = 'deps/lua/src/'
    for lib in ('io', 'os'):
        edit(lua+'linit.c', '  {LUA_'+lib.upper()+'LIBNAME, luaopen_'+lib+'},\n')
    # Keep the error handler but omit debug hooks and access to the registry.
    section(lua+'ldblib.c', '  {"debug", db_debug}', '  {"traceback", db_errorfb}')
    for name in ('dofile', 'loadfile', 'load', 'loadstring'):
        edit(lua+'lbaselib.c', '  {"'+name+'", luaB_'+name+'},\n')
    edit(lua+'loadlib.c', '  {"loadlib", ll_loadlib},\n')
    edit(lua+'loadlib.c', 'loader_preload, loader_Lua, loader_C, loader_Croot, NULL',
         'loader_preload, NULL')
    edit(lua+'ldo.c', 'int c = luaZ_lookahead(p->z);',
         'int c = luaZ_lookahead(p->z);\n  if (c == LUA_SIGNATURE[0]) luaG_runerror(L, "Text scripts only");')
    edit('lutro.c', '''   luaL_dostring(L, "io.stdout:setvbuf('no')");''')
    edit('filesystem.c', "os.getenv('WINDIR')", 'nil')
    edit('filesystem.c', '{ "write",       fs_write },')
    edit('filesystem.c', '{ "setIdentity", fs_setIdentity },')
    section('lutro.c', '   strlcpy(identity, gamedir,', '   const char *conffile')
    edit('lutro.c', '   dofile(L, conffile);',
         '   if (PHYSFS_exists(conffile) && dofile(L, conffile)) return 0;')
    section('lutro.c', '      settings.width          = lua_tointeger', '      settings.live_call_load',
            '''      double w = lua_tonumber(L, -4), h = lua_tonumber(L, -3);
      if (!(w >= 1 && w <= 1024 && h >= 1 && h <= 1024 &&
            (unsigned)w == w && (unsigned)h == h)) return 0;
      settings.width = (unsigned)w;
      settings.height = (unsigned)h;
      settings.live_enable = false;
''')
    section('lutro.c', '      // It exists, so call lutro.load().', '\n   }',
            '      if(lutro_pcall(L, 0, 0)) { lua_settop(L, oldtop); return 0; }')
    section('lutro.c', 'size_t lutro_serialize_size(void)', 'void lutro_cheat_set', _STATE)
    section('lutro_window.c', '   settings.width = luaL_checknumber', '   lua_pop(L, n);',
            '''   if (luaL_checknumber(L, 1) != settings.width || luaL_checknumber(L, 2) != settings.height)
      return luaL_error(L, "Use the fixed startup dimensions.");
''')
    section('libretro.c', '   // Always get the perf interface', '\n}')
    edit('libretro.c', 'double frame_time = 0;', 'double frame_time = 1.0/60;\ndouble rv_elapsed;')
    edit('libretro.c', 'void retro_set_input_state(', _PAD + '\nvoid retro_set_input_state(')
    edit('libretro.c', 'settings.input_cb = cb;', 'settings.input_cb = rv_pad;')
    section('libretro.c', 'static void frame_time_cb(', 'void retro_run(')
    section('libretro.c', '   struct retro_frame_time_callback frame_cb', '\n}', '''
   rv_elapsed = 0;
   return info && info->path && lutro_load(info->path) && lutro_serialize_size() > 4;''')
    section('libretro.c', '   // Workaround a crash on Windows', '\n}')
    edit('libretro.c', '   lutro_run(frame_time);', '   rv_elapsed += frame_time;\n   lutro_run(frame_time);')
    edit('timer.c', 'lua_pushnumber(L, perf_cb.get_time_usec() / 1000000.0);',
         'extern double rv_elapsed;\n   lua_pushnumber(L, rv_elapsed);')

