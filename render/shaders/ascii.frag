// The picture redrawn as green text characters on a 100x60 grid (4x5 glyphs, bit-packed).
vec4 effect(vec2 uv) {
    vec2 cell = vec2(8.0, 10.0);
    vec2 p = uv * u_size;
    vec2 c = floor(p / cell);
    float l = luma(src((c + 0.5) * cell / u_size).rgb);
    float n = 0.0;                       // . : + * # @ and a full block, by brightness
    if (l > 0.08) n = 4.0;
    if (l > 0.18) n = 16448.0;
    if (l > 0.30) n = 20032.0;
    if (l > 0.42) n = 675402.0;
    if (l > 0.55) n = 719610.0;
    if (l > 0.70) n = 433031.0;
    if (l > 0.86) n = 1048575.0;
    vec2 g = floor(mod(p, cell) / 2.0);  // glyph pixel, 2x2 screen pixels each
    float on = mod(floor(n / exp2((4.0 - g.y) * 4.0 + (3.0 - g.x))), 2.0);
    return vec4(vec3(0.2, 1.0, 0.35) * on * (0.55 + 0.45 * l), 1.0);
}
