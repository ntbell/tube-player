// Old PC colours: black, cyan, magenta and white, dithered on 320x240 pixels.
float bayer2(vec2 a) { return mod(a.x * 2.0 + a.y * 3.0, 4.0); }
vec4 effect(vec2 uv) {
    vec2 grid = vec2(320.0, 240.0);
    vec2 b = floor(uv * grid);
    vec2 m = mod(b, 4.0);
    float t = (4.0 * bayer2(mod(m, 2.0)) + bayer2(floor(m / 2.0)) + 0.5) / 16.0 - 0.5;
    vec3 c = clamp(src((b + 0.5) / grid).rgb + t * 0.35, 0.0, 1.0);
    vec3 best = vec3(0.0);
    float bd = length(c);
    vec3 p = vec3(0.33, 1.0, 1.0); float d = distance(c, p); if (d < bd) { bd = d; best = p; }
    p = vec3(1.0, 0.33, 1.0); d = distance(c, p); if (d < bd) { bd = d; best = p; }
    p = vec3(1.0); d = distance(c, p); if (d < bd) { best = p; }
    return vec4(best, 1.0);
}
