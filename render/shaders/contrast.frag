vec4 effect(vec2 uv) { return vec4(clamp((src(uv).rgb - 0.5) * 1.5 + 0.5, 0.0, 1.0), 1.0); }
