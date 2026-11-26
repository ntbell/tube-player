vec4 effect(vec2 uv) {
    vec3 c = src(uv).rgb;
    return vec4(clamp(mix(vec3(luma(c)), c, 1.7), 0.0, 1.0), 1.0);
}
