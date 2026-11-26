vec4 effect(vec2 uv) {
    return vec4(vec3(luma(src(uv).rgb)), 1.0);
}
