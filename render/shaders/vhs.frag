// Worn tape: wobble, smeared colour, a rolling tracking band and noise.
vec4 effect(vec2 uv) {
    float t = u_time;
    float line = floor(uv.y * u_size.y);
    float wob = sin(uv.y * 10.0 + t * 1.7) * 0.0018 + (hash(vec2(line, floor(t * 30.0))) - 0.5) * 0.0012;
    float band = 1.0 - smoothstep(0.0, 0.035, abs(uv.y - fract(0.85 + t * 0.05)));
    vec2 p = vec2(uv.x + wob + band * 0.03 * (hash(vec2(line, t)) - 0.5), uv.y);
    float y = luma(src(p).rgb);
    vec3 ch = (src(p + vec2(0.006, 0.0)).rgb + src(p + vec2(0.012, 0.0)).rgb) * 0.5;
    vec3 col = (ch - luma(ch)) * 0.8 + y;
    col = mix(col, vec3(hash(vec2(uv.x * 400.0, line + t))), band * 0.5);
    col += (hash(uv * u_size + u_rand * 100.0) - 0.5) * 0.08;
    col = col * 0.92 + 0.04;
    return vec4(clamp(col, 0.0, 1.0), 1.0);
}
