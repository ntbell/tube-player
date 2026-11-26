//!HOOK MAIN
//!BIND HOOKED
//!DESC tube: crt scanlines
vec4 hook() {
    vec4 c = HOOKED_tex(HOOKED_pos);
    float row = HOOKED_pos.y * HOOKED_size.y;
    float line = 0.72 + 0.28 * (0.5 + 0.5 * sin(row * 2.0944));
    return vec4(clamp(c.rgb * line * 1.12, 0.0, 1.0), c.a);
}
