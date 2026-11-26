vec4 effect(vec2 uv) {
    vec3 c = src(uv).rgb;
    float n = hash(uv * u_size + vec2(u_rand * 137.0, u_rand * 71.0)) - 0.5;
    return vec4(clamp(c + n * 0.22, 0.0, 1.0), 1.0);
}
