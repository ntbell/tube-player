// Newspaper-print dots on a 45-degree grid, sized by darkness.
vec4 effect(vec2 uv) {
    const float cell = 7.0;
    const float a = 0.785398;
    mat2 rot = mat2(cos(a), sin(a), -sin(a), cos(a));
    vec2 r = rot * (uv * u_size);
    vec2 center = (floor(r / cell) + 0.5) * cell;
    vec3 col = src(clamp((center * rot) / u_size, 0.0, 1.0)).rgb;
    float d = length(r - center) / cell;
    float radius = sqrt(1.0 - luma(col)) * 0.7;
    float ink = 1.0 - smoothstep(radius - 0.06, radius + 0.06, d);
    return vec4(mix(vec3(0.97, 0.95, 0.89), col * 0.75, ink), 1.0);
}
