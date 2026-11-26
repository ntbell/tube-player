// Shadows in deep violet, highlights in warm orange.
vec4 effect(vec2 uv) {
    float l = luma(src(uv).rgb);
    return vec4(mix(vec3(0.10, 0.05, 0.35), vec3(1.0, 0.55, 0.25), smoothstep(0.05, 0.95, l)), 1.0);
}
