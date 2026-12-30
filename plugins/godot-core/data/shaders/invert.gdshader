shader_type canvas_item;
render_mode unshaded;

uniform sampler2D scene : hint_screen_texture, repeat_disable, filter_nearest;

void fragment() {
	vec4 pixel = textureLod(scene, SCREEN_UV, 0.0);
	COLOR = vec4(1.0 - pixel.rgb, 1.0);
}
