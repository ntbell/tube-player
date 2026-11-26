//!HOOK MAIN
//!BIND HOOKED
//!DESC tube: vintage
vec4 hook() {
    vec2 uv = HOOKED_pos;
    vec3 c = HOOKED_tex(uv).rgb;
    const mat3 m = mat3(0.393, 0.349, 0.272,
                        0.769, 0.686, 0.534,
                        0.189, 0.168, 0.131);
    vec3 s = clamp(m * c, 0.0, 1.0);
    s = mix(s, vec3(0.92, 0.86, 0.72), 0.12);          // faded blacks
    s = (s - 0.5) * 0.92 + 0.5;                          // softer contrast
    float d = distance(uv, vec2(0.5));
    s *= 1.0 - 0.65 * smoothstep(0.3, 0.85, d);          // vignette
    vec2 p = uv * HOOKED_size + vec2(random * 137.0, random * 71.0);
    float n = fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453) - 0.5;
    return vec4(clamp(s + n * 0.12, 0.0, 1.0), 1.0);
}
