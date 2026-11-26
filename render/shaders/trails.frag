//! feedback
// Moving things leave fading ghost copies behind them.
vec4 effect(vec2 uv) {
    return vec4(mix(src(uv).rgb, prev(uv).rgb, 0.75), 1.0);
}
