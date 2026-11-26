//! feedback
// Only moving things glow hot. Each frame's brightness is kept in alpha to compare with the next.
vec4 effect(vec2 uv) {
    float l = luma(src(uv).rgb);
    vec4 p = prev(uv);
    float h = max(smoothstep(0.04, 0.25, abs(l - p.a)), p.r * 0.92);  // red channel = heat
    return vec4(h, h * h * 0.9, 0.2 * (1.0 - h) + l * 0.18 + h * h * h * h, l);
}
