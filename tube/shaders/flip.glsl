//!HOOK MAIN
//!BIND HOOKED
//!DESC tube: flip
vec4 hook() {
    vec2 uv = vec2(HOOKED_pos.x, 1.0 - HOOKED_pos.y);
    return HOOKED_tex(uv);
}
