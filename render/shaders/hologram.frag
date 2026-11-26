// See-through cyan projection: scan bars, flicker, colour fringes and the odd jitter.
vec4 effect(vec2 uv) {
    float t = u_time;
    float jit = (hash(vec2(floor(uv.y * 60.0), floor(t * 12.0))) - 0.5) * 0.006 * step(0.9, hash(vec2(floor(t * 6.0), 3.0)));
    vec2 q = uv + vec2(jit, 0.0);
    float l = luma(src(q).rgb);
    float lr = luma(src(q + vec2(0.004, 0.0)).rgb);
    float lb = luma(src(q - vec2(0.004, 0.0)).rgb);
    float scan = 0.65 + 0.35 * sin(uv.y * u_size.y * 1.2 - t * 8.0);
    float flick = 0.9 + 0.1 * hash(vec2(floor(t * 20.0), 1.0));
    return vec4((vec3(lr * 0.35, l * 0.95, lb) * scan * flick + vec3(0.0, 0.05, 0.07)) * 1.25, 1.0);
}
