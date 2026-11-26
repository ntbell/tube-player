vec4 effect(vec2 uv) {
    vec3 c = src(uv).rgb;
    float line = 0.72 + 0.28 * (0.5 + 0.5 * sin(uv.y * u_size.y * 2.0944));
    return vec4(clamp(c * line * 1.12, 0.0, 1.0), 1.0);
}
