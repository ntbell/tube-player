vec4 effect(vec2 uv) {
    const mat3 m = mat3(0.393, 0.349, 0.272,
                        0.769, 0.686, 0.534,
                        0.189, 0.168, 0.131);
    vec3 s = clamp(m * src(uv).rgb, 0.0, 1.0);
    s = mix(s, vec3(0.92, 0.86, 0.72), 0.12);          // faded blacks
    s = (s - 0.5) * 0.92 + 0.5;                          // softer contrast
    s *= 1.0 - 0.65 * smoothstep(0.3, 0.85, distance(uv, vec2(0.5)));  // vignette
    float n = hash(uv * u_size + vec2(u_rand * 137.0, u_rand * 71.0)) - 0.5;
    return vec4(clamp(s + n * 0.12, 0.0, 1.0), 1.0);
}
