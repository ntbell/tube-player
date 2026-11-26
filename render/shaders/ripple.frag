// Water-like rings spreading out from the centre.
vec4 effect(vec2 uv) {
    vec2 p = uv - 0.5;
    float d = length(p * vec2(u_size.x / u_size.y, 1.0));
    vec2 off = p / (d + 0.0001) * sin(d * 40.0 - u_time * 4.0) * 0.008;
    return src(clamp(uv + off, 0.0, 1.0));
}
