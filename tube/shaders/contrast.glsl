//!HOOK MAIN
//!BIND HOOKED
//!DESC tube: high contrast
vec4 hook() {
    vec4 c = HOOKED_tex(HOOKED_pos);
    return vec4(clamp((c.rgb - 0.5) * 1.5 + 0.5, 0.0, 1.0), c.a);
}
