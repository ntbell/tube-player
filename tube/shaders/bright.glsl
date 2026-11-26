//!HOOK MAIN
//!BIND HOOKED
//!DESC tube: bright
vec4 hook() {
    vec4 c = HOOKED_tex(HOOKED_pos);
    return vec4(clamp(c.rgb + 0.18, 0.0, 1.0), c.a);
}
