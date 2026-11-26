//!HOOK MAIN
//!BIND HOOKED
//!DESC tube: film grain
vec4 hook() {
    vec4 c = HOOKED_tex(HOOKED_pos);
    vec2 p = HOOKED_pos * HOOKED_size + vec2(random * 137.0, random * 71.0);
    float n = fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453) - 0.5;
    return vec4(clamp(c.rgb + n * 0.22, 0.0, 1.0), c.a);
}
