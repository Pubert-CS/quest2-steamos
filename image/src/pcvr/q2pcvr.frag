#version 450
/* q2pcvr.frag (desk-442) - lens pass of SteamVR's compositor for the PC's picture, in place of two shaders of its own
 * (resources/shaders/vulkan) while PC VR is switched on:
 *   distort_ps_achromatic_se2       a picture from the PC, no menu          its gamma is wrong here, everything too bright (128 -> 188)
 *   distort_ps_achromatic_layered   any picture with a menu over it (MENU)  knows no YCbCr: the PC's picture is purple
 * Same bindings as those.  The PC's picture is one image per eye in raw YCbCr (Cr, Y, Cb in r, g, b): the whole field of view, coarse,
 * and next to it the middle again, sharp.  Where they are comes in the 7th matrix of the eye in the scene block:
 *   row 0..3, x: the part of the view that is sharp (left, top, right, bottom)    y: the whole view, same order
 *   w: row 0 = flags of the picture (bit 15: packed like this; bit 17: nothing sharp; bit 18: YCoCg); row 2, 3 = where the sharp one is
 * Build: tools/build_pcvr_shaders.sh */
layout(set = 0, binding = 9) uniform texture2D scene[3];
layout(set = 0, binding = 13) uniform texture2D menus;       // colour already multiplied by its alpha
layout(set = 0, binding = 25) uniform sampler smp;
#ifdef NEWER   /* SteamVR of December 2026 (Quest 3S) */
layout(set = 0, binding = 4, std140) uniform View { vec4 a[12]; vec4 tint; vec4 b[5]; uint eye; } view;
#define FINE vec2(r[0].z, r[1].z)      // the sharp one's size
#else
#define FINE size
layout(set = 0, binding = 4, std140) uniform View { vec4 a[10]; vec4 tint; vec4 b[5]; uint eye; } view;
#endif
layout(set = 0, binding = 6, std140) uniform Scene { vec4 row[59]; } block;      // 16 bytes a row; an eye's 7 matrices are 28 rows
layout(location = 1) noperspective in vec4 uv;               // xy: scene, zw: menus
layout(location = 3) flat in uint image;
layout(location = 0) out vec4 color;

vec3 q2rgb(vec4 s, uint flags)
{
	float y = s.g, cb = s.b - 128 / 255.0, cr = s.r - 128 / 255.0;
	vec3 c = vec3(y + 1.5748 * cr, y - 0.1873 * cb - 0.4681 * cr, y + 1.8556 * cb);      // BT.709, full range
	if ((flags & 4u) != 0u) { float co = s.r * 2 - 1, cg = s.b * 2 - 1; c = vec3(y + co - cg, y + cg, y - co - cg); }
	c = clamp(c, 0, 1);
	return mix(c / 12.92, pow((c + 0.055) / 1.055, vec3(2.4)), greaterThan(c, vec3(0.04045)));   // the target wants linear light
}
float rim(vec2 p, float from, float to) { p = abs(p * 2 - 1); return 1 - clamp((max(p.x, p.y) - from) / (to - from), 0, 1); }
vec3 pc(vec4 r[4], uint flags)
{
	vec4 mid = vec4(r[0].x, r[1].x, r[2].x, r[3].x), all = vec4(r[0].y, r[1].y, r[2].y, r[3].y);
	vec2 size = all.zw - all.xy, p = (uv.xy - mid.xy) / (mid.zw - mid.xy);
	vec3 coarse = q2rgb(texture(sampler2D(scene[0], smp), uv.xy), flags);
	vec3 sharp = q2rgb(texture(sampler2D(scene[0], smp), p * FINE + vec2(r[2].w, r[3].w)), flags);
	float w = (flags & 2u) != 0u ? 0 : rim(p, 0.8, 0.99);
	return mix(coarse, sharp, w) * rim((uv.xy - all.xy) / size, 0.95, 0.99);
}
void main()
{
	uint at = view.eye == 0u ? 27u : 55u;
	vec4 r[4] = vec4[4](block.row[at], block.row[at + 1], block.row[at + 2], block.row[at + 3]);
	uint kind = floatBitsToUint(r[0].w); vec3 c;
#ifdef MENU
	if ((kind & 0x8000u) != 0u) c = pc(r, kind >> 16);
	else c = texture(sampler2D(scene[image], smp), uv.xy).rgb;
	vec4 m = texture(sampler2D(menus, smp), uv.zw); c = m.rgb + c * (1 - m.a);
#else
	c = pc(r, kind >> 16);
#endif
#ifdef DEBUG   /* the scene block as bits, 8x8 pixels each: a word per column, lowest bit at the top.  Words: rows 0-2, 27-30, 55-58 */
	ivec2 q = ivec2(floor((gl_FragCoord.xy - vec2(400, 500)) / 8));
	if (q.x >= 0 && q.x < 44 && q.y >= 0 && q.y < 32) {
		int n = q.x / 4; vec4 v = block.row[n < 3 ? n : n < 7 ? 24 + n : 48 + n];
		c = vec3((floatBitsToUint(v[q.x & 3]) >> q.y) & 1u);
	}
#endif
	color = vec4(c * view.tint.rgb, 1);
}
