//! feedback
// Slow phosphor: bright parts fade out gradually (green lingers longest), leaving glowing trails.
vec4 effect(vec2 uv) {
    vec3 old = prev(uv).rgb * vec3(0.84, 0.92, 0.78);
    return vec4(max(src(uv).rgb, old), 1.0);
}
