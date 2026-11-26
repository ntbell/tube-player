// Curved tube: bulging glass, scanlines, RGB phosphor stripes, soft edges.
vec4 effect(vec2 uv) {
    vec2 p = uv * 2.0 - 1.0;
    p *= 1.0 + 0.06 * dot(p, p);
    vec2 q = p * 0.5 + 0.5;
    vec3 c = src(clamp(q, 0.0, 1.0)).rgb;
    float scan = 0.7 + 0.3 * sin(q.y * u_size.y * 3.14159);
    float m = mod(floor(q.x * u_size.x), 3.0);
    vec3 mask = vec3(0.78) + 0.22 * vec3(step(m, 0.5), step(abs(m - 1.0), 0.5), step(1.5, m));
    vec2 e = 1.0 - smoothstep(0.96, 1.0, abs(p));
    return vec4(clamp(c * scan * mask * 1.3, 0.0, 1.0) * e.x * e.y, 1.0);
}
