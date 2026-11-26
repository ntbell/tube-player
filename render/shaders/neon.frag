// Glowing rainbow outlines on black (Sobel edges).
vec4 effect(vec2 uv) {
    vec2 px = 1.5 / u_size;
    float tl = luma(src(uv + px * vec2(-1.0, -1.0)).rgb);
    float t  = luma(src(uv + px * vec2( 0.0, -1.0)).rgb);
    float tr = luma(src(uv + px * vec2( 1.0, -1.0)).rgb);
    float l  = luma(src(uv + px * vec2(-1.0,  0.0)).rgb);
    float r  = luma(src(uv + px * vec2( 1.0,  0.0)).rgb);
    float bl = luma(src(uv + px * vec2(-1.0,  1.0)).rgb);
    float b  = luma(src(uv + px * vec2( 0.0,  1.0)).rgb);
    float br = luma(src(uv + px * vec2( 1.0,  1.0)).rgb);
    float gx = (tr + 2.0 * r + br) - (tl + 2.0 * l + bl);
    float gy = (bl + 2.0 * b + br) - (tl + 2.0 * t + tr);
    float e = smoothstep(0.1, 0.5, sqrt(gx * gx + gy * gy));
    vec3 hue = 0.5 + 0.5 * cos(6.2832 * (uv.x * 0.6 + uv.y * 0.4 + u_time * 0.12 + vec3(0.0, 0.33, 0.67)));
    return vec4(hue * e * 1.4, 1.0);
}
