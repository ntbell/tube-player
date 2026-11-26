// Grainy black-and-white security camera: lens bulge, rolling bar, dark edges.
vec4 effect(vec2 uv) {
    vec2 p = uv * 2.0 - 1.0;
    p *= 0.92 + 0.08 * dot(p, p);
    vec2 q = p * 0.5 + 0.5;
    float l = (luma(src(clamp(q, 0.0, 1.0)).rgb) - 0.5) * 1.25 + 0.5;
    float bar = 0.86 + 0.14 * smoothstep(0.0, 0.08, abs(fract(q.y - u_time * 0.12) - 0.5));
    float scan = 0.93 + 0.07 * sin(q.y * u_size.y * 3.14159);
    float v = 1.0 - 0.7 * smoothstep(0.5, 1.2, length(p));
    float n = (hash(uv * u_size + u_rand * 100.0) - 0.5) * 0.18;
    vec2 e = 1.0 - smoothstep(0.97, 1.0, abs(p));
    return vec4(vec3(0.9, 1.0, 0.92) * clamp(l * bar * scan * v + n, 0.0, 1.0) * e.x * e.y, 1.0);
}
