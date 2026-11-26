// Eight mirrored wedges around the centre, slowly turning.
vec4 effect(vec2 uv) {
    float aspect = u_size.x / u_size.y;
    vec2 p = (uv - 0.5) * vec2(aspect, 1.0);
    float r = length(p);
    float a = atan(p.y, p.x) + u_time * 0.2;
    const float seg = 6.2831853 / 8.0;
    a = abs(mod(a, seg) - seg * 0.5);
    vec2 q = vec2(cos(a), sin(a)) * r;
    q.x /= aspect;
    return src(clamp(q + 0.5, 0.0, 1.0));
}
