// Brightness mapped to a heat-camera palette.
vec4 effect(vec2 uv) {
    float l = luma(src(uv).rgb);
    vec3 c = mix(vec3(0.0, 0.0, 0.25), vec3(0.5, 0.0, 0.8), smoothstep(0.0, 0.25, l));
    c = mix(c, vec3(1.0, 0.1, 0.1), smoothstep(0.25, 0.5, l));
    c = mix(c, vec3(1.0, 0.85, 0.0), smoothstep(0.5, 0.75, l));
    c = mix(c, vec3(1.0), smoothstep(0.75, 1.0, l));
    return vec4(c, 1.0);
}
