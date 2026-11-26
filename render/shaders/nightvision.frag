// Green image intensifier: grain, faint lines, dark round edge.
vec4 effect(vec2 uv) {
    float l = pow(luma(src(uv).rgb), 0.8) * 1.3;
    float n = hash(uv * u_size + u_rand * 100.0) - 0.5;
    float scan = 0.9 + 0.1 * sin(uv.y * u_size.y * 1.5);
    float v = 1.0 - smoothstep(0.35, 0.75, distance(uv, vec2(0.5)));
    return vec4(vec3(0.1, 1.0, 0.2) * clamp(l + n * 0.25, 0.0, 1.0) * scan * v, 1.0);
}
