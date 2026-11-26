//! feedback
// Broken compression: most blocks keep dragging the old picture instead of updating;
// a clean frame comes through every few seconds.
vec4 effect(vec2 uv) {
    vec2 blk = floor(uv * vec2(50.0, 37.5));
    vec3 cur = src(uv).rgb;
    vec2 dir = (vec2(hash(blk + 3.1), hash(blk + 7.7)) - 0.5) * 0.004;
    float refresh = step(0.9, fract(u_time / 6.0));
    float mosh = step(0.25, hash(blk + floor(u_time * 2.0))) * (1.0 - refresh);
    return vec4(mix(cur, prev(uv - dir).rgb, 0.93 * mosh), 1.0);
}
