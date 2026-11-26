//! feedback
// Old handheld screen: visible RGB subpixels, 4-bit colour and slow, ghosting pixels.
vec4 effect(vec2 uv) {
    vec2 p = uv * u_size;
    vec3 col = floor(src((floor(p / 4.0) + 0.5) * 4.0 / u_size).rgb * 15.0 + 0.5) / 15.0;
    vec2 f = mod(p, 4.0);
    vec3 mask = vec3(step(f.x, 1.0), step(1.0, f.x) * step(f.x, 2.0), step(2.0, f.x) * step(f.x, 3.0));
    vec3 lcd = col * (mask * 0.85 + 0.15) * step(f.y, 3.0) * 1.5 + vec3(0.03, 0.04, 0.03);
    return vec4(mix(lcd, prev(uv).rgb, 0.45), 1.0);
}
