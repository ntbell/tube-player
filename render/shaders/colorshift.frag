vec4 effect(vec2 uv) {
    const mat3 toYIQ = mat3(0.299, 0.596, 0.211,
                            0.587, -0.274, -0.523,
                            0.114, -0.322, 0.312);
    const mat3 fromYIQ = mat3(1.0, 1.0, 1.0,
                              0.956, -0.272, -1.106,
                              0.621, -0.647, 1.703);
    float a = u_time * 0.45;
    vec3 yiq = toYIQ * src(uv).rgb;
    float i = yiq.y * cos(a) - yiq.z * sin(a);
    float q = yiq.y * sin(a) + yiq.z * cos(a);
    return vec4(clamp(fromYIQ * vec3(yiq.x, i, q), 0.0, 1.0), 1.0);
}
