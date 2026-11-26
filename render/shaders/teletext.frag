// Chunky 8-colour block mosaic like TV text pages (40x25 characters of 2x3 blocks).
vec4 effect(vec2 uv) {
    vec2 grid = vec2(80.0, 75.0);
    vec2 b = floor(uv * grid);
    vec3 c = step(0.45, src((b + 0.5) / grid).rgb);
    vec2 f = fract(uv * grid);
    return vec4(c * mix(0.8, 1.0, step(0.06, f.x) * step(0.06, f.y)), 1.0);
}
