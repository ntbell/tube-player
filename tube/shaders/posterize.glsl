//!HOOK MAIN
//!BIND HOOKED
//!DESC tube: posterize
vec4 hook() {
    vec4 c = HOOKED_tex(HOOKED_pos);
    return vec4(clamp(floor(c.rgb * 4.0) / 3.0, 0.0, 1.0), c.a);
}
