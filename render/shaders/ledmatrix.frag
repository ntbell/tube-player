// Glowing round LEDs on black, like a stadium or bus sign.
vec4 effect(vec2 uv) {
    const float pitch = 10.0;
    vec2 p = uv * u_size;
    vec3 col = src((floor(p / pitch) + 0.5) * pitch / u_size).rgb;
    col = floor(col * 3.0 + 0.5) / 3.0;
    float d = length(mod(p, pitch) - pitch * 0.5) / (pitch * 0.5);
    float led = 1.0 - smoothstep(0.55, 0.85, d);
    float glow = 0.25 * (1.0 - smoothstep(0.6, 1.4, d));
    return vec4(col * (led + glow) * 1.2 + 0.02, 1.0);
}
