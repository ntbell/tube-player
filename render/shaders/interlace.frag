//! feedback
// Interlaced fields: each frame refreshes only every other line, so motion combs.
vec4 effect(vec2 uv) {
    float line = floor(uv.y * u_size.y);
    if (mod(line + u_frame, 2.0) < 1.0) {
        return vec4(src(uv).rgb, 1.0);
    }
    return vec4(prev(uv).rgb * 0.97, 1.0);
}
