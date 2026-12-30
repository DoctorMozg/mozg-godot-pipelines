# Godot shader recipes

Local checks on 2026-12-31 used Godot 4.7.2 on Linux. The bundled fixture covers flash, wind and inversion. Separate scratch scenes checked atlas edges, dissolve endpoints and reconstructed depth on the same desktop renderers. Verify device behavior in the destination scene.

## Run the examples

In a fresh Godot project, copy the plugin's `data/shaders` directory to `res://shaders`. Add this entry to `godotkit.json`. Merge it with existing entries if needed.

```json
{"tests":{"entries":[{"script":"res://shaders/effects_test.gd","native":true}]}}
```

Run `godotkit check` and `godotkit test --native --require-run --log-dir .godotkit/shader-logs`. The local example produced eight checks with zero failures on Forward+, Mobile and Compatibility on desktop Linux. The fixture uses [post-draw readback](https://docs.godotengine.org/en/4.7/classes/class_viewport.html) and a small tolerance for color quantization. Keep readback out of performance measurements.

## Flash one sprite

Attach a ShaderMaterial using `flash.gdshader` to both sprites. Set the instance value on the damaged sprite. Tween it back to zero, canceling any previous fade. For older targets without the [canvas instance API](https://docs.godotengine.org/en/4.4/classes/class_canvasitem.html), use a separate material with an ordinary uniform and its material setter.

In a [canvas fragment](https://docs.godotengine.org/en/4.7/tutorials/shaders/shader_reference/canvas_item_shader.html), incoming `COLOR` already incorporates texture and modulation. Sampling the same texture and multiplying again squares alpha. For warped sampling, pass vertex color through a varying and multiply the displaced sample by that tint once. For premultiplied textures, keep RGB scaled by alpha and use `blend_premul_alpha`.

## Outline a sprite sheet frame

Use nearest filtering for pixel art. Give each frame transparent padding inside its drawn rectangle equal to the outline radius. A fragment shader cannot color pixels beyond its geometry. Check parent clipping and TextureRect stretch in UI.

For a regular Sprite2D region, `UV` already addresses the atlas. The [canvas renderer](https://github.com/godotengine/godot/blob/4.7.2-stable/servers/rendering/renderer_rd/renderer_canvas_render_rd.cpp) can encode flips with signed sizes.

```glsl
shader_type canvas_item;
varying vec4 vertex_tint;
const vec2 taps[] = {vec2(1, 0), vec2(-1, 0), vec2(0, 1), vec2(0, -1)};

void vertex() {
    vertex_tint = COLOR;
}

void fragment() {
    if (COLOR.a == 0.0) {
        float rim = 0.0;
        for (int i = 0; i < taps.length(); i++) {
            vec2 uv = UV + taps[i] * TEXTURE_PIXEL_SIZE;
            vec2 local = (uv - REGION_RECT.xy) / abs(REGION_RECT.zw);
            if (all(greaterThanEqual(local, vec2(0.0))) && all(lessThan(local, vec2(1.0)))) {
                rim = max(rim, textureLod(TEXTURE, uv, 0.0).a);
            }
        }
        COLOR = vec4(1.0, 1.0, 1.0, rim) * vertex_tint;
    }
}
```

This example uses a white outline and cardinal neighbors. Include diagonals for square corners. A texel grows with sprite scale. Test flipped frames beside a solid, differently colored frame. Linear filtering also needs inset sample centers and mip-safe padding.

## Dissolve without a final speck

Use a linear grayscale mask. For a Sprite2D frame, replace the mask UV with `(UV - REGION_RECT.xy) / abs(REGION_RECT.zw)`. With straight alpha, multiply existing coverage by the surviving fraction.

```glsl
shader_type canvas_item;

uniform sampler2D mask : filter_linear, repeat_disable;
uniform float progress : hint_range(0.0, 1.0);
uniform float softness : hint_range(0.001, 0.5) = 0.05;

void fragment() {
    float s = max(softness, 0.001);
    float edge = mix(-s, 1.0 + s, progress);
    COLOR.a *= smoothstep(edge - s, edge + s, texture(mask, UV).r);
}
```

These illustrative defaults keep [smoothstep](https://docs.godotengine.org/en/4.7/tutorials/shaders/shader_reference/shader_functions.html) edges ordered. Check a mask containing pure black and white at both endpoints. Keep any burn rim inside surviving coverage.

## Bend a mesh

Assign `wind.gdshader` as the material override on a vertical QuadMesh. Call `mat.set_shader_parameter(&"phase", angle)` or `mat.SetShaderParameter("phase", angle);` with a float in radians. Derive the phase from simulation time when replay matters. The shader assumes a root at UV.y equal to one. Use vertex paint for irregular meshes, subdivide for a curved bend and allow culling margin for maximum displacement.

The example is unshaded for repeatable pixels. For a [lit surface](https://docs.godotengine.org/en/4.7/tutorials/shaders/shader_reference/spatial_shader.html), remove that mode, update normals for large bends and supply material outputs for default lighting. Mark albedo with `source_color`, normal maps with `hint_normal`, and keep roughness linear. For foliage use [alpha scissor](https://docs.godotengine.org/en/4.7/tutorials/3d/standard_material_3d.html) with a coverage mask. Check shadows, intersections and distance. Blended glass needs separate sorting checks.

## Read the screen or depth

Place a ColorRect with `invert.gdshader` after the content to invert. Put unaffected HUD elements later. In 2D, successive readers can see the same [screen copy](https://docs.godotengine.org/en/4.7/tutorials/shaders/screen-reading_shaders.html). Insert BackBufferCopy before the next reader if it needs the previous result. Include the entire sampling radius in the copied region. In 3D, the opaque copy excludes transparent geometry.

For a spatial depth effect, sample a `hint_depth_texture, filter_nearest, repeat_disable` sampler at `SCREEN_UV`. Pass the raw sample as `depth` inside the fragment stage. Follow the [projection convention](https://docs.godotengine.org/en/4.7/tutorials/shaders/advanced_postprocessing.html) for the active renderer.

```glsl
vec3 ndc = vec3(SCREEN_UV * 2.0 - 1.0, depth);
#if CURRENT_RENDERER == RENDERER_COMPATIBILITY
    ndc.z = depth * 2.0 - 1.0;
#endif
vec4 view = INV_PROJECTION_MATRIX * vec4(ndc, 1.0);
float axial_depth = -view.z / view.w;
```

Check known near and far surfaces. Avoid manually reversing depth before inverse projection. Guard normal-roughness sampler declarations and reads with `#if CURRENT_RENDERER == RENDERER_FORWARD_PLUS`. Supply depth-only edges on other renderers.

## Identify the cost

Log `RenderingServer.get_current_rendering_method()` and `get_current_rendering_driver_name()` to catch fallbacks. Separate [pipeline compilation](https://docs.godotengine.org/en/4.7/tutorials/performance/pipeline_compilations.html) on the first visible draw from steady-state GPU time. Repeat the same camera path with the effect disabled and enabled. Lower resolution to probe [fill cost](https://docs.godotengine.org/en/4.7/tutorials/performance/gpu_optimization.html). Check texture taps, transparent layers and screen copies before simplifying arithmetic. Report device, renderer, resolution and sample range.
