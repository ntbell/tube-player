//!HOOK MAIN
//!BIND HOOKED
//!DESC tube: mirror
vec4 hook() {
    vec2 uv = vec2(1.0 - HOOKED_pos.x, HOOKED_pos.y);
    return HOOKED_tex(uv);
}
