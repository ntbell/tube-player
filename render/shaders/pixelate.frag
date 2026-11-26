vec4 effect(vec2 uv) {
    vec2 blocks = u_size / 8.0;
    return src((floor(uv * blocks) + 0.5) / blocks);
}
