// Cheap-lens colour fringes that grow towards the edges.
vec4 effect(vec2 uv) {
    vec2 d = uv - 0.5;
    float k = 0.072 * dot(d, d);
    return vec4(src(0.5 + d * (1.0 + k)).r, src(uv).g, src(0.5 + d * (1.0 - k)).b, 1.0);
}
