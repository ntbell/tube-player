// RF interference: drifting diagonal rainbow beat bars and a fine herringbone that come and go.
vec4 effect(vec2 uv) {
    vec3 col = src(uv).rgb;
    vec2 px = uv * u_size;
    float t = u_time;
    float bars = sin((px.x * 0.9 + px.y * 0.35) * 0.05 - t * 2.5);
    float herring = sin(px.x * 1.6 + sin(px.y * 0.8) * 3.0 + t * 18.0);
    float strength = 0.55 + 0.45 * sin(t * 0.37);
    vec3 rainbow = 0.5 + 0.5 * cos(6.2832 * (vec3(0.0, 0.33, 0.67) + bars * 0.2 + t * 0.05));
    col = mix(col, col * rainbow * 1.5, 0.3 * strength * (0.5 + 0.5 * bars));
    col += herring * 0.045 * strength;
    return vec4(clamp(col, 0.0, 1.0), 1.0);
}
