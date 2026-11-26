// Lens bulge: the centre is magnified, the corners stay put.
vec4 effect(vec2 uv) {
    vec2 p = uv * 2.0 - 1.0;
    vec2 q = p * (0.55 + 0.225 * dot(p, p));
    return src(clamp(q * 0.5 + 0.5, 0.0, 1.0));
}
