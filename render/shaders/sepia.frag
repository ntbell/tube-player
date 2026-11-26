vec4 effect(vec2 uv) {
    const mat3 m = mat3(0.393, 0.349, 0.272,
                        0.769, 0.686, 0.534,
                        0.189, 0.168, 0.131);
    return vec4(clamp(m * src(uv).rgb, 0.0, 1.0), 1.0);
}
