//!HOOK MAIN
//!BIND HOOKED
//!DESC tube: rotate 180
vec4 hook() {
    return HOOKED_tex(vec2(1.0) - HOOKED_pos);
}
