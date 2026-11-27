// Multipath reception: reflected signals arrive late, so faint copies sit to the right.
vec4 effect(vec2 uv) {
    vec3 c = src(uv).rgb;
    vec3 g1 = src(uv - vec2(0.022, 0.0)).rgb;
    vec3 g2 = src(uv - vec2(0.058, 0.0)).rgb;
    vec3 col = c * 0.72 + g1 * 0.2 + g2 * 0.08;
    col = mix(vec3(luma(col)), col, 0.85) * 1.04;           // a little washed out, like weak reception
    return vec4(clamp(col, 0.0, 1.0), 1.0);
}
