#version 450

// Each cabinet describes its clear glass in the native pixels of its picture.
#pragma parameter RV_Left "Glass left" 272.0 0.0 4096.0 1.0
#pragma parameter RV_Top "Glass top" 70.0 0.0 4096.0 1.0
#pragma parameter RV_Width "Glass width" 1128.0 1.0 4096.0 1.0
#pragma parameter RV_Height "Glass height" 666.0 1.0 4096.0 1.0
#pragma parameter RV_Glass "Reflections outside game" 0.0 0.0 0.15 0.01

layout(std140, set = 0, binding = 0) uniform UBO {
    mat4 MVP;
    vec4 FinalViewportSize;
    vec4 SourceSize;
    float OriginalAspectRotated;
    float RV_Left, RV_Top, RV_Width, RV_Height, RV_Glass;
} global;
layout(push_constant) uniform Push {
    uint Rotation;
} params;

vec2 turn(vec2 uv, uint n) {
    if (n == 1u) return vec2(uv.y, 1.0 - uv.x);
    if (n == 2u) return 1.0 - uv;
    if (n == 3u) return vec2(1.0 - uv.y, uv.x);
    return uv;
}

#pragma stage vertex
layout(location = 0) in vec4 Position;
layout(location = 1) in vec2 TexCoord;
layout(location = 0) out vec2 screenUV;
void main() {
    gl_Position = global.MVP * Position;
    // Only the cartridge picture follows rotation. The controls stay upright.
    screenUV = turn(TexCoord, params.Rotation);
}

#pragma stage fragment
layout(location = 0) in vec2 screenUV;
layout(location = 0) out vec4 FragColor;
layout(set = 0, binding = 1) uniform sampler2D Source;
layout(set = 0, binding = 2) uniform sampler2D Cabinet;

vec3 gamePixel(vec2 uv) {
    return texture(Source, turn(uv, (4u - params.Rotation) & 3u)).rgb;
}

void main() {
    vec2 canvas = vec2(textureSize(Cabinet, 0));
    vec2 viewport = global.FinalViewportSize.xy;
    vec2 scale = viewport / canvas;
    vec2 pixel = (screenUV - 0.5) * viewport / min(scale.x, scale.y) + canvas * 0.5;
    vec2 glass = vec2(global.RV_Width, global.RV_Height);
    vec2 delta = pixel - vec2(global.RV_Left, global.RV_Top) - glass * 0.5;
    vec2 src = global.SourceSize.xy;
    bool quarterTurn = (params.Rotation & 1u) != 0u;
    float aspect = global.OriginalAspectRotated;
    if (!(aspect > 0.0)) {
        aspect = quarterTurn ? src.y / src.x : src.x / src.y;
    } else if (quarterTurn && src.x > src.y && aspect > 1.0) {
        // FBNeo can report a portrait display aspect for a landscape buffer.
        // In that case the frontend has already inverted it a second time.
        aspect = 1.0 / aspect;
    }
    vec2 size = vec2(aspect, 1.0) * min(glass.x / aspect, glass.y);
    vec2 game = delta / size + 0.5;
    if (all(lessThan(abs(delta), size * 0.5))) {
        FragColor = vec4(gamePixel(game), 1.0);
        return;
    }
    vec2 uv = pixel / canvas;
    if (any(greaterThan(abs(uv - 0.5), vec2(0.5)))) {
        FragColor = vec4(0.0, 0.0, 0.0, 1.0);
        return;
    }
    vec3 frame = texture(Cabinet, uv).rgb;
    // Keep a faint spill from the picture on the inner glass only.
    if (global.RV_Glass > 0.0 && all(lessThan(abs(delta), glass * 0.5))) {
        vec2 gap = max(abs(delta) - size * 0.5, vec2(0.0));
        vec2 mirror = clamp(1.0 - abs(1.0 - abs(game)), 0.01, 0.99);
        vec2 blur = vec2(0.0, 0.009);
        vec3 tint = (gamePixel(mirror) + gamePixel(mirror + blur) + gamePixel(mirror - blur)) / 3.0;
        frame += tint * global.RV_Glass * exp(-length(gap) / 25.0);
    }
    FragColor = vec4(frame, 1.0);
}
