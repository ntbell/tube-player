//!HOOK MAIN
//!BIND HOOKED
//!DESC tube: pixelate
vec4 hook() {
    vec2 blocks = HOOKED_size / 8.0;
    vec2 uv = (floor(HOOKED_pos * blocks) + 0.5) / blocks;
    return HOOKED_tex(uv);
}
