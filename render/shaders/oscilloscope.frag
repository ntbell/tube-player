//! feedback
// Green phosphor outlines that glow and linger, like a vector display.
vec4 effect(vec2 uv) {
    vec2 px = 1.5 / u_size;
    float l = luma(src(uv - vec2(px.x, 0.0)).rgb), r = luma(src(uv + vec2(px.x, 0.0)).rgb);
    float t = luma(src(uv - vec2(0.0, px.y)).rgb), b = luma(src(uv + vec2(0.0, px.y)).rgb);
    float e = smoothstep(0.06, 0.3, length(vec2(r - l, b - t)));
    return vec4(max(vec3(0.25, 1.0, 0.45) * e, prev(uv).rgb * 0.86), 1.0);
}
