// A whirlpool at the centre that winds and unwinds.
vec4 effect(vec2 uv) {
    float aspect = u_size.x / u_size.y;
    vec2 p = (uv - 0.5) * vec2(aspect, 1.0);
    float ang = (1.0 - smoothstep(0.0, 0.6, length(p))) * 2.5 * sin(u_time * 0.4);
    float s = sin(ang), c = cos(ang);
    p = vec2(c * p.x - s * p.y, s * p.x + c * p.y);
    p.x /= aspect;
    return src(clamp(p + 0.5, 0.0, 1.0));
}
