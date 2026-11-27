// A tired power supply: bright scenes make the picture swell and dim, with a faint mains wobble.
vec4 effect(vec2 uv) {
    // Rough picture brightness from five fixed spots (the same texels for every pixel, so cheap).
    float avg = (luma(src(vec2(0.25, 0.25)).rgb) + luma(src(vec2(0.75, 0.25)).rgb)
               + luma(src(vec2(0.5, 0.5)).rgb)
               + luma(src(vec2(0.25, 0.75)).rgb) + luma(src(vec2(0.75, 0.75)).rgb)) * 0.2;
    float grow = 1.0 + 0.04 * avg + 0.004 * sin(u_time * 6.0);
    vec2 p = (uv - 0.5) / grow + 0.5;
    if (p.x < 0.0 || p.x > 1.0 || p.y < 0.0 || p.y > 1.0) {
        return vec4(0.0, 0.0, 0.0, 1.0);
    }
    return vec4(src(p).rgb * (1.08 - 0.25 * avg), 1.0);
}
