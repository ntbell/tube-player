//!HOOK MAIN
//!BIND HOOKED
//!DESC tube: colour shift
vec4 hook() {
    vec4 c = HOOKED_tex(HOOKED_pos);
    const mat3 toYIQ = mat3(0.299, 0.596, 0.211,
                            0.587, -0.274, -0.523,
                            0.114, -0.322, 0.312);
    const mat3 fromYIQ = mat3(1.0, 1.0, 1.0,
                              0.956, -0.272, -1.106,
                              0.621, -0.647, 1.703);
    float a = float(frame) * 0.015;
    vec3 yiq = toYIQ * c.rgb;
    float i = yiq.y * cos(a) - yiq.z * sin(a);
    float q = yiq.y * sin(a) + yiq.z * cos(a);
    return vec4(clamp(fromYIQ * vec3(yiq.x, i, q), 0.0, 1.0), c.a);
}
