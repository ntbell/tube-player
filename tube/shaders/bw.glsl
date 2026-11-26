//!HOOK MAIN
//!BIND HOOKED
//!DESC tube: black and white
vec4 hook() {
    vec4 c = HOOKED_tex(HOOKED_pos);
    float y = dot(c.rgb, vec3(0.299, 0.587, 0.114));
    return vec4(vec3(y), c.a);
}
