// Kaleidoscope with cycling rainbow colours and a breathing zoom.
vec3 hueRotate(vec3 c, float a) {
    const mat3 toYIQ = mat3(0.299, 0.596, 0.211, 0.587, -0.274, -0.523, 0.114, -0.322, 0.312);
    const mat3 fromYIQ = mat3(1.0, 1.0, 1.0, 0.956, -0.272, -1.106, 0.621, -0.647, 1.703);
    vec3 y = toYIQ * c;
    float ca = cos(a), sa = sin(a);
    return fromYIQ * vec3(y.x, y.y * ca - y.z * sa, y.y * sa + y.z * ca);
}
vec4 effect(vec2 uv) {
    float aspect = u_size.x / u_size.y;
    vec2 p = (uv - 0.5) * vec2(aspect, 1.0);
    p /= 1.0 + 0.2 * sin(u_time * 0.6);
    float r = length(p);
    float a = atan(p.y, p.x) - u_time * 0.25;
    const float seg = 6.2831853 / 6.0;
    a = abs(mod(a, seg) - seg * 0.5);
    vec2 q = vec2(cos(a), sin(a)) * r;
    q.x /= aspect;
    vec3 c = hueRotate(src(clamp(q + 0.5, 0.0, 1.0)).rgb, u_time * 1.2 + r * 6.0);
    return vec4(clamp(mix(vec3(luma(c)), c, 1.8), 0.0, 1.0), 1.0);
}
