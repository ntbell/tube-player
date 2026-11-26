// Four shades of green with ordered dithering on 4x4-pixel dots.
float bayer2(vec2 a) { return mod(a.x * 2.0 + a.y * 3.0, 4.0); }
vec4 effect(vec2 uv) {
    vec2 grid = vec2(200.0, 150.0);
    vec2 b = floor(uv * grid);
    float l = luma(src((b + 0.5) / grid).rgb);
    vec2 m = mod(b, 4.0);
    float t = (4.0 * bayer2(mod(m, 2.0)) + bayer2(floor(m / 2.0)) + 0.5) / 16.0;
    float level = clamp(floor(l * 3.0 + t), 0.0, 3.0);
    vec3 c = vec3(0.059, 0.220, 0.059);
    c = mix(c, vec3(0.188, 0.384, 0.188), step(0.5, level));
    c = mix(c, vec3(0.545, 0.675, 0.059), step(1.5, level));
    c = mix(c, vec3(0.608, 0.737, 0.059), step(2.5, level));
    return vec4(c, 1.0);
}
