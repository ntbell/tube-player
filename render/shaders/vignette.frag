vec4 effect(vec2 uv) {
    float v = 1.0 - 0.75 * smoothstep(0.3, 0.8, distance(uv, vec2(0.5)));
    return vec4(src(uv).rgb * v, 1.0);
}
