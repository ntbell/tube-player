//!HOOK MAIN
//!BIND HOOKED
//!DESC tube: vignette
vec4 hook() {
    vec4 c = HOOKED_tex(HOOKED_pos);
    float d = distance(HOOKED_pos, vec2(0.5));
    float v = 1.0 - 0.75 * smoothstep(0.3, 0.8, d);
    return vec4(c.rgb * v, c.a);
}
