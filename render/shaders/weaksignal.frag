// A weak signal: reception wanders between clean, snowy and nearly gone.
vec4 effect(vec2 uv) {
    float t = u_time;
    float s = 0.55 + 0.3 * sin(t * 0.23) + 0.25 * sin(t * 0.61 + 1.3);  // signal strength
    float snow = smoothstep(0.6, 0.0, s);                                // 0 clean .. 1 heavy snow
    float line = floor(uv.y * u_size.y);
    float jitter = (hash(vec2(line, floor(t * 30.0))) - 0.5) * 0.012 * snow;
    vec3 col = src(vec2(uv.x + jitter, uv.y)).rgb;
    col = mix(col, vec3(luma(col)), snow * 0.7);                         // colour goes first
    col = mix(col, vec3(0.45), snow * 0.25);                             // then contrast
    float n = hash(floor(uv * u_size / 2.0) + u_rand * 91.0);
    col = mix(col, vec3(n), snow * 0.85);
    return vec4(col, 1.0);
}
