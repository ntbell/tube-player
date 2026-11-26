// Mostly fine, then bursts where the picture rolls, tears and breaks into static.
vec4 effect(vec2 uv) {
    float t = u_time;
    float slot = floor(t * 2.0);
    float amt = step(0.7, hash(vec2(slot, 9.1))) * hash(vec2(slot, 2.3));
    vec2 q = vec2(uv.x, fract(uv.y + fract(t * 0.9) * amt));
    q.x = fract(q.x + (hash(vec2(floor(uv.y * 90.0), floor(t * 25.0))) - 0.5) * 0.08 * amt);
    vec3 c = src(q).rgb;
    float n = hash(uv * u_size + u_rand * 311.0);
    c = mix(c, vec3(n), clamp(amt * 1.2, 0.0, 0.9) * step(0.3, hash(vec2(floor(uv.y * 40.0), floor(t * 20.0)))));
    float bar = 1.0 - 0.6 * amt * (1.0 - smoothstep(0.0, 0.05, abs(fract(uv.y - t * 1.5) - 0.5)));
    return vec4((c + (n - 0.5) * 0.05) * bar, 1.0);
}
