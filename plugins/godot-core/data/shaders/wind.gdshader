shader_type spatial;
render_mode unshaded;

uniform float phase = 0.0;
uniform float amplitude = 0.5;
uniform vec4 tint : source_color = vec4(0.0, 1.0, 0.0, 1.0);

void vertex() {
	VERTEX.x += amplitude * sin(phase) * (1.0 - UV.y);
}

void fragment() {
	ALBEDO = tint.rgb;
}
