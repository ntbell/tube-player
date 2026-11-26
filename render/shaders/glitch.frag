// Bursts of sliced rows, split colour channels and inverted blocks.
vec4 effect(vec2 uv) {
    float t = floor(u_time * 15.0);
    float burst = step(0.82, hash(vec2(t, 7.31)));
    float r = hash(vec2(floor(uv.y * 30.0), t));
    float shift = (r - 0.5) * 0.15 * step(0.75, r) * burst;
    vec2 p = vec2(fract(uv.x + shift), uv.y);
    float split = 0.004 + burst * 0.025 * hash(vec2(t, 1.7));
    vec3 c = vec3(src(p + vec2(split, 0.0)).r, src(p).g, src(p - vec2(split, 0.0)).b);
    float inv = step(0.985, hash(floor(uv * vec2(16.0, 12.0)) + t)) * burst;
    return vec4(mix(c, 1.0 - c, inv), 1.0);
}
