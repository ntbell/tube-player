//!HOOK MAIN
//!BIND HOOKED
//!DESC tube: vivid
vec4 hook() {
    vec4 c = HOOKED_tex(HOOKED_pos);
    float y = dot(c.rgb, vec3(0.299, 0.587, 0.114));
    return vec4(clamp(mix(vec3(y), c.rgb, 1.7), 0.0, 1.0), c.a);
}
