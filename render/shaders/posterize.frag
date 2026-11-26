vec4 effect(vec2 uv) {
    return vec4(clamp(floor(src(uv).rgb * 4.0) / 3.0, 0.0, 1.0), 1.0);
}
