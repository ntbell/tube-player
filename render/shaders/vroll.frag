// Lost vertical hold: the picture rolls slowly upwards, with a black blanking bar between frames.
vec4 effect(vec2 uv) {
    float pos = u_time * 0.1 + 0.02 * sin(u_time * 1.3);    // a loose hold knob: uneven speed
    float y = fract(uv.y + pos) * 1.08;                      // 8% of each cycle is the bar
    if (y > 1.0) {
        float sync = step(0.6, fract((y - 1.0) * 40.0));     // faint sync stripes inside the bar
        return vec4(vec3(0.03 + 0.04 * sync), 1.0);
    }
    float edge = smoothstep(0.0, 0.04, y) * smoothstep(1.0, 0.96, y);
    return vec4(src(vec2(uv.x, y)).rgb * (0.8 + 0.2 * edge), 1.0);
}
