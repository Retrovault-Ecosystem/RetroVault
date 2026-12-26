/* RetroVault addition to Timo Kloss' LowRes NX 1.2, under the zlib license.
   This is a modified port. Only serialized game values cross process restarts.
   The original tokenized BASIC, its label map, ROM and host callbacks stay in
   the fresh interpreter. The worker separately binds this slot to one game
   and one build. One pad, no disk, keyboard, touch panel or program editor. */
#include <stddef.h>
#include <stdint.h>
#include "variables.h"

#define NX_BYTES (1024u*1024u)
typedef struct {
    uint8_t *next;
    size_t left;
    bool load;
} NxCursor;

static bool nx_bytes(NxCursor *c, void *p, size_t n)
{
    if (n > c->left) return false;
    if (c->load) memcpy(p, c->next, n);
    else memcpy(c->next, p, n);
    c->next += n;
    c->left -= n;
    return true;
}

#define FIELD(x) do { if (!nx_bytes(c, &(x), sizeof(x))) return false; } while (0)
#define BOOL(x) do { uint8_t b = c->load ? 0 : !!(x); FIELD(b); \
    if (b > 1) return false; if (c->load) (x) = b; } while (0)

/* No host address, including a pointer to a BASIC string, is persisted. */
static bool nx_token(NxCursor *c, struct Token **slot)
{
    struct Tokenizer *t = &core->interpreter->tokenizer;
    int n = -1;
    if (!c->load && *slot) n = (int)(*slot - t->tokens);
    FIELD(n);
    if (n < -1 || n > t->numTokens || n >= MAX_TOKENS) return false;
    if (c->load) *slot = n < 0 ? NULL : &t->tokens[n];
    return true;
}

static bool nx_value(NxCursor *c, enum ValueType type, union Value *v)
{
    if (type == ValueTypeFloat) {
        FIELD(v->floatValue);
        return __builtin_isfinite(v->floatValue);
    }
    if (type != ValueTypeString) return false;
    uint32_t n = UINT32_MAX;
    if (!c->load && v->stringValue) {
        size_t length = strlen(v->stringValue->chars);
        if (length > NX_BYTES) return false;
        n = (uint32_t)length;
    }
    FIELD(n);
    if (n == UINT32_MAX) return true; /* unset array cell */
    if (n > c->left) return false;
    if (c->load) {
        if (memchr(c->next,0,n)) return false;
        v->stringValue = rcstring_new((const char *)c->next,n);
        if (!v->stringValue) return false;
    } else {
        memcpy(c->next, v->stringValue->chars, n);
    }
    c->next += n;
    c->left -= n;
    return true;
}

/* An alias in a SUB can name a scalar or an element of an array. Use
   independent indices so the restore does not depend on allocation order.
   Scalar aliases are rebased to the destination, not the temporary copy. */
static bool nx_alias(NxCursor *c, struct Interpreter *p, int item)
{
    struct SimpleVariable *v = &p->simpleVariables[item];
    int id = -1, pos = -1;
    if (!c->load) {
        for (int j = 0; j < item; ++j)
            if (&p->simpleVariables[j].v == v->v.reference) id = j;
        for (int j = 0; j < p->numArrayVariables; ++j) {
            const struct ArrayVariable *a = &p->arrayVariables[j];
            if (a->isReference) continue;
            uintptr_t diff = (uintptr_t)v->v.reference - (uintptr_t)a->values;
            if (diff % sizeof(union Value) || diff/sizeof(union Value) >= (unsigned)a->numValues)
                continue;
            id = j;
            pos = (int)(diff / sizeof(union Value));
        }
    }
    FIELD(id); FIELD(pos);
    if (id < 0) return false;
    if (pos == -1) {
        if (id >= item || p->simpleVariables[id].type != v->type ||
            p->simpleVariables[id].isReference) return false;
        if (c->load) v->v.reference = &core->interpreter->simpleVariables[id].v;
    } else {
        if (pos < 0 || id >= p->numArrayVariables) return false;
        struct ArrayVariable *a = &p->arrayVariables[id];
        if (a->type != v->type || a->isReference || pos >= a->numValues) return false;
        if (c->load) v->v.reference = &a->values[pos];
    }
    return true;
}

static bool nx_variables(NxCursor *c, struct Interpreter *p)
{
    int count = p->numArrayVariables;
    FIELD(count);
    if (count < 0 || count > MAX_ARRAY_VARIABLES) return false;
    for (int k = 0; k < count; ++k) {
        struct ArrayVariable *v = &p->arrayVariables[k];
        FIELD(v->symbolIndex); FIELD(v->subLevel); BOOL(v->isReference); FIELD(v->type);
        if (v->symbolIndex < 0 || v->symbolIndex >= MAX_SYMBOLS ||
            v->subLevel < -1 || v->subLevel > p->subLevel ||
            (v->type != ValueTypeString && v->type != ValueTypeFloat)) return false;
        FIELD(v->numDimensions);
        if (v->numDimensions < 1 || v->numDimensions > MAX_ARRAY_DIMENSIONS) return false;
        int size = 1;
        for (int j = 0; j < v->numDimensions; ++j) {
            FIELD(v->dimensionSizes[j]);
            int n = v->dimensionSizes[j];
            if (n <= 0 || n > MAX_ARRAY_SIZE / size) return false;
            size *= n;
        }
        if (v->isReference) {
            int id = -1;
            if (!c->load)
                for (int j = 0; j < k; ++j)
                    if (!p->arrayVariables[j].isReference && v->values == p->arrayVariables[j].values) id = j;
            FIELD(id);
            if (id < 0 || id >= k) return false;
            struct ArrayVariable *a = &p->arrayVariables[id];
            if (a->isReference || a->numValues != size || a->type != v->type ||
                v->numDimensions != a->numDimensions ||
                memcmp(v->dimensionSizes,a->dimensionSizes,v->numDimensions*sizeof(int))) return false;
            if (c->load) v->values = a->values;
        } else {
            if (c->load) {
                v->numValues = size;
                v->values = calloc(size, sizeof(union Value));
                if (!v->values) return false;
                p->numArrayVariables = k+1;
            }
            if (size != v->numValues) return false;
            for (int j = 0; j < size; ++j)
                if (!nx_value(c, v->type, &v->values[j])) return false;
        }
        if (c->load) p->numArrayVariables = k+1;
    }
    count = p->numSimpleVariables;
    FIELD(count);
    if (count < 0 || count > MAX_SIMPLE_VARIABLES) return false;
    for (int k = 0; k < count; ++k) {
        struct SimpleVariable *v = &p->simpleVariables[k];
        FIELD(v->symbolIndex); FIELD(v->subLevel); BOOL(v->isReference); FIELD(v->type);
        if (v->symbolIndex < 0 || v->symbolIndex >= MAX_SYMBOLS ||
            v->subLevel < -1 || v->subLevel > p->subLevel ||
            (v->type != ValueTypeString && v->type != ValueTypeFloat)) return false;
        if (v->isReference) {
            if (!nx_alias(c,p,k)) return false;
        } else if (!nx_value(c, v->type, &v->v) ||
                   (v->type == ValueTypeString && !v->v.stringValue)) return false;
        if (c->load) p->numSimpleVariables = k+1;
    }
    return true;
}

struct NxFrame {
    struct Machine machine;
    struct MachineInternals internals;
    struct Overlay overlay;
    struct CoreInput input;
    long frame;
    bool pause, previousPause, previousInput;
};

/* Store only the value tail, skipping the host's initial Core pointer. */
#define BODY(x, first) do { size_t off = (size_t)((uint8_t*)&(x).first - (uint8_t*)&(x)); \
    if (!nx_bytes(c, &(x).first, sizeof(x)-off)) return false; } while (0)

static bool nx_transfer(NxCursor *c, struct Interpreter *p, struct NxFrame *f)
{
    uint32_t magic = 0x31584e52;
    FIELD(magic);
    if (magic != 0x31584e52) return false;
    /* The bottom 32 KiB of the machine is the immutable ROM. */
    BODY(f->machine, videoRam);
    FIELD(f->internals);
    struct AudioInternals *a = &f->internals.audioInternals;
    if (a->readBufferIndex < 0 || a->readBufferIndex >= NUM_AUDIO_BUFFERS ||
        a->writeBufferIndex < -1 || a->writeBufferIndex >= NUM_AUDIO_BUFFERS) return false;
    FIELD(f->overlay.plane); BODY(f->overlay.textLib, charAttr);
    FIELD(f->overlay.timer); FIELD(f->overlay.messageTimer);
    FIELD(f->input); FIELD(f->frame);
    BOOL(f->pause); BOOL(f->previousPause); BOOL(f->previousInput);
    FIELD(p->state);
    if ((p->state != StateEvaluate && p->state != StatePaused) || !nx_token(c, &p->pc) ||
        !p->pc) return false;
    FIELD(p->subLevel); FIELD(p->cycles); FIELD(p->interruptOverCycles);
    if (p->subLevel < 0 || p->subLevel > 127) return false;
    BOOL(p->handlesPause);
    FIELD(p->cpuLoadDisplay); FIELD(p->cpuLoadMax); FIELD(p->cpuLoadTimer);
    FIELD(p->numLabelStackItems);
    if (p->numLabelStackItems < 0 || p->numLabelStackItems > MAX_LABEL_STACK_ITEMS) return false;
    for (int n = 0; n < p->numLabelStackItems; ++n) {
        struct LabelStackItem *l = &p->labelStackItems[n];
        FIELD(l->type);
        if ((unsigned)l->type > LabelTypeONCALL || !nx_token(c,&l->token)) return false;
    }
    BOOL(p->isSingleLineIf);
    if (!nx_variables(c,p) ||
        !nx_token(c,&p->currentDataToken) || !nx_token(c,&p->currentDataValueToken) ||
        !nx_token(c,&p->currentOnRasterToken) || !nx_token(c,&p->currentOnVBLToken)) return false;
    FIELD(p->waitCount); BOOL(p->exitEvaluation);
    FIELD(p->lastFrameGamepads); FIELD(p->lastFrameIOStatus);
    FIELD(p->timer); FIELD(p->seed); BOOL(p->isKeyboardOptional);
    BODY(p->textLib, charAttr); FIELD(p->spritesLib.lastHit);
    BODY(p->audioLib, sourceAddress);
    if (!__builtin_isfinite(p->timer) || p->timer < 0 || p->timer >= TIMER_WRAP_VALUE ||
        f->frame < 0 || f->frame > INT64_MAX/2 ||
        p->textLib.inputLength < 0 || p->textLib.inputLength > INPUT_BUFFER_SIZE) return false;
    if (c->load)
        for (size_t n = 0; n < c->left; ++n) if (c->next[n]) return false;
    return true;
}

static void nx_drop(struct Interpreter *p)
{
    var_freeSimpleVariables(p,-1);
    var_freeArrayVariables(p,-1);
}

RETRO_API size_t retro_serialize_size(void) { return NX_BYTES; }

RETRO_API bool retro_serialize(void *data, size_t size)
{
    if (!data || size != NX_BYTES || !core || mainState != MainStateRunningProgram) return false;
    struct NxFrame f = {*core->machine, *core->machineInternals, *core->overlay,
                        coreInput, ticks, hasPressesPause, hasPressesPauseLastUpdate, hasUsedInputLastUpdate};
    NxCursor cur = {(uint8_t*)data, size, false};
    memset(data, 0, size);
    return nx_transfer(&cur, core->interpreter, &f);
}

RETRO_API bool retro_unserialize(const void *data, size_t size)
{
    if (!data || size != NX_BYTES || !core || mainState != MainStateRunningProgram) return false;
    struct Interpreter *p = malloc(sizeof(*p));
    if (!p) return false;
    *p = *core->interpreter;
    memset(p->arrayVariables, 0, sizeof(p->arrayVariables));
    memset(p->simpleVariables, 0, sizeof(p->simpleVariables));
    p->numSimpleVariables = p->numArrayVariables = 0;
    p->lastVariableValue = NULL;
    struct NxFrame f = {0};
    f.machine = *core->machine;
    f.overlay.textLib.core = core;
    NxCursor cur = {(uint8_t*)data, size, true};
    bool ok = nx_transfer(&cur, p, &f);
    if (ok) {
        nx_drop(core->interpreter);
        *core->interpreter = *p;
        *core->machine = f.machine;
        *core->machineInternals = f.internals;
        *core->overlay = f.overlay;
        coreInput = f.input;
        ticks = f.frame;
        hasPressesPause = f.pause;
        hasPressesPauseLastUpdate = f.previousPause;
        hasUsedInputLastUpdate = f.previousInput;
    } else nx_drop(p);
    free(p);
    return ok;
}
#undef FIELD
#undef BODY
#undef BOOL
