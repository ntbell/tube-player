vec4 effect(vec2 uv) { return vec4(clamp(src(uv).rgb + 0.18, 0.0, 1.0), 1.0); }
