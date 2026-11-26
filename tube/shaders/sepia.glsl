//!HOOK MAIN
//!BIND HOOKED
//!DESC tube: sepia
vec4 hook() {
    vec4 c = HOOKED_tex(HOOKED_pos);
    const mat3 m = mat3(0.393, 0.349, 0.272,
                        0.769, 0.686, 0.534,
                        0.189, 0.168, 0.131);
    return vec4(clamp(m * c.rgb, 0.0, 1.0), c.a);
}
