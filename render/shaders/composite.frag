// Composite video: colour travels in a narrow band, so it smears to the right of sharp brightness,
// and a fine checker ("dot crawl") creeps along colour edges.
vec4 effect(vec2 uv) {
    float dx = 1.0 / u_size.x;
    vec3 c0 = src(uv).rgb;
    vec3 c1 = src(uv - vec2(3.0 * dx, 0.0)).rgb;
    vec3 c2 = src(uv - vec2(7.0 * dx, 0.0)).rgb;
    vec3 c3 = src(uv - vec2(11.0 * dx, 0.0)).rgb;
    vec3 chroma = (c1 + c2 + c3) / 3.0;
    vec3 col = luma(c0) + (chroma - luma(chroma)) * 1.15;
    vec2 px = floor(uv * u_size);
    float crawl = step(2.0, mod(px.x + px.y + u_frame, 4.0)) - 0.5;
    col += crawl * length(c0 - c1) * 0.18;
    return vec4(clamp(col, 0.0, 1.0), 1.0);
}
