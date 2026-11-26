// False-colour infrared film: greens turn pink-red, blues go dark.
vec4 effect(vec2 uv) {
    vec3 c = src(uv).rgb;
    vec3 ir = vec3(c.g * 1.15 + c.r * 0.15, c.r * 0.55 + c.b * 0.15, c.b * 0.65 + c.r * 0.05);
    ir = mix(vec3(luma(ir)), ir, 1.35);
    return vec4(clamp((ir - 0.5) * 1.15 + 0.5, 0.0, 1.0), 1.0);
}
