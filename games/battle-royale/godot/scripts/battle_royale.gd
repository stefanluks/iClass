extends Node3D

const SEND_INTERVAL := 0.1
var peer: WebSocketPeer
var state := "connecting"
var ticket := ""
var sent_ticket := false
var retry_after := 0.0
var send_after := 0.0
var ticket_url := ""
var csrf_token := ""

var camera: Camera3D
var arena: Node3D
var zone: MeshInstance3D
var hud: Label
var crosshair: Label
var avatars := {}
var my_id := ""
var yaw := 0.0
var pitch := 0.0
var initialized_aim := false
var alive := false


func _ready() -> void:
	camera = Camera3D.new()
	camera.position = Vector3(12, 21, 33)
	camera.rotation_degrees.x = -31
	add_child(camera)
	var light := DirectionalLight3D.new()
	light.rotation_degrees = Vector3(-55, -30, 0)
	add_child(light)
	var environment_node := WorldEnvironment.new()
	var environment := Environment.new()
	environment.background_mode = Environment.BG_COLOR
	environment.background_color = Color("#26394a")
	environment.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	environment.ambient_light_color = Color("#e1edff")
	environment.ambient_light_energy = 0.65
	environment_node.environment = environment
	add_child(environment_node)

	var ui := CanvasLayer.new()
	add_child(ui)
	hud = Label.new()
	hud.position = Vector2(16, 12)
	hud.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	hud.size.x = get_viewport().get_visible_rect().size.x - 32
	get_viewport().size_changed.connect(_resize_hud)
	hud.add_theme_color_override("font_outline_color", Color("#101927"))
	hud.add_theme_constant_override("outline_size", 8)
	ui.add_child(hud)
	crosshair = Label.new()
	crosshair.text = "+"
	crosshair.set_anchors_and_offsets_preset(Control.PRESET_CENTER)
	crosshair.position -= Vector2(5, 13)
	crosshair.hide()
	ui.add_child(crosshair)

	if not OS.has_feature("web"):
		hud.text = "Abra o Battle Royale pela página autenticada do iClass."
		return
	var page_config: Variant = JavaScriptBridge.eval("""
		(() => {
			const config = window.parent.document.getElementById("battle-royale-config");
			return config ? JSON.stringify({
				ticket: new URL(config.dataset.ticket, location.href).href,
				csrf: config.querySelector('input[name="csrfmiddlewaretoken"]').value
			}) : '';
		})()
	""", true)
	var credentials: Variant = JSON.parse_string(str(page_config)) if page_config else null
	if not credentials is Dictionary:
		hud.text = "Abra o Battle Royale pela página autenticada do iClass."
		return
	ticket_url = credentials.ticket
	csrf_token = credentials.csrf
	_request_ticket()


func _resize_hud() -> void:
	hud.size.x = get_viewport().get_visible_rect().size.x - 32


func _request_ticket() -> void:
	hud.text = "Conectando ao iClass…"
	var request := HTTPRequest.new()
	request.timeout = 8
	request.max_redirects = 0
	add_child(request)
	var err := request.request(
		ticket_url, PackedStringArray(["X-CSRFToken: " + csrf_token]), HTTPClient.METHOD_POST
	)
	if err != OK:
		request.queue_free()
		_disconnected()
		return
	var response: Array = await request.request_completed
	request.queue_free()
	if response[0] == HTTPRequest.RESULT_REDIRECT_LIMIT_REACHED or response[1] in [403, 404]:
		ticket = "denied"
	elif response[0] != HTTPRequest.RESULT_SUCCESS:
		_disconnected()
		return
	else:
		var json: Variant = JSON.parse_string(response[3].get_string_from_utf8())
		ticket = str(json.get("ticket", "")) if json is Dictionary else ""
	if ticket == "denied":
		_set_state("expired")
		hud.text = "Acesso encerrado. Volte ao lobby para verificar sua sessão ou aposta."
		return
	if ticket.is_empty():
		_disconnected()
		return
	var socket_url := str(JavaScriptBridge.eval(
		'(location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/battle-royale/ws/"',
		true
	))
	peer = WebSocketPeer.new()
	sent_ticket = false
	if peer.connect_to_url(socket_url) != OK:
		_disconnected()


func _disconnected() -> void:
	if state in ["finished", "cancelled", "expired"]:
		return
	hud.text = "Conexão interrompida. Reconectando…"
	Input.mouse_mode = Input.MOUSE_MODE_VISIBLE
	crosshair.hide()
	retry_after = 2.0
	peer = null


func _process(delta: float) -> void:
	if peer == null:
		if retry_after > 0:
			retry_after -= delta
			if retry_after <= 0:
				_request_ticket()
		return
	peer.poll()
	while peer.get_available_packet_count() > 0:
		var data: Variant = JSON.parse_string(peer.get_packet().get_string_from_utf8())
		if data is Dictionary:
			_render_snapshot(data)
	var socket_state := peer.get_ready_state()
	if socket_state == WebSocketPeer.STATE_CLOSED:
		var close_code := peer.get_close_code()
		peer = null
		if close_code == 4001:
			_set_state("expired")
			Input.mouse_mode = Input.MOUSE_MODE_VISIBLE
			crosshair.hide()
			hud.text = "O jogo foi aberto em outra aba. Volte ao lobby para jogar aqui."
			return
		_disconnected()
		return
	if socket_state != WebSocketPeer.STATE_OPEN or state in ["finished", "cancelled", "expired"]:
		return
	if not sent_ticket:
		peer.send_text(JSON.stringify({"ticket": ticket}))
		ticket = ""
		sent_ticket = true
	send_after -= delta
	if send_after <= 0:
		send_after = SEND_INTERVAL
		_send_controls()


func _send_controls() -> void:
	var horizontal := 0
	var forward := 0
	var fire := false
	if state == "playing" and alive and Input.mouse_mode == Input.MOUSE_MODE_CAPTURED:
		horizontal = int(Input.is_physical_key_pressed(KEY_D)) - int(Input.is_physical_key_pressed(KEY_A))
		forward = int(Input.is_physical_key_pressed(KEY_W)) - int(Input.is_physical_key_pressed(KEY_S))
		fire = Input.is_mouse_button_pressed(MOUSE_BUTTON_LEFT)
	peer.send_text(JSON.stringify({
		"horizontal": horizontal, "forward": forward, "yaw": yaw,
		"pitch": pitch, "fire": fire,
	}))


func _unhandled_input(event: InputEvent) -> void:
	if state != "playing" or not alive:
		return
	if event is InputEventMouseButton and event.button_index == MOUSE_BUTTON_LEFT and event.pressed:
		Input.mouse_mode = Input.MOUSE_MODE_CAPTURED
	if event is InputEventKey and event.keycode == KEY_ESCAPE and event.pressed:
		Input.mouse_mode = Input.MOUSE_MODE_VISIBLE
	if event is InputEventMouseMotion and Input.mouse_mode == Input.MOUSE_MODE_CAPTURED:
		yaw = wrapf(yaw - event.relative.x * 0.0025, -PI, PI)
		pitch = clampf(pitch - event.relative.y * 0.0025, -1.45, 1.45)
	crosshair.visible = Input.mouse_mode == Input.MOUSE_MODE_CAPTURED


func _box(size: Vector3, position_3d: Vector3, tint: Color) -> MeshInstance3D:
	var instance := MeshInstance3D.new()
	var geometry := BoxMesh.new()
	geometry.size = size
	instance.mesh = geometry
	var material := StandardMaterial3D.new()
	material.albedo_color = tint
	instance.material_override = material
	instance.position = position_3d
	return instance


func _build_arena(data: Dictionary) -> void:
	arena = Node3D.new()
	add_child(arena)
	var radius := float(data.arena)
	var span := radius * 2.0
	arena.add_child(_box(Vector3(span, 0.3, span), Vector3(0, -0.15, 0), Color("#778e88")))
	for edge in [-radius, radius]:
		arena.add_child(_box(Vector3(span, 2.3, 0.3), Vector3(0, 1.15, edge), Color("#42596c")))
		arena.add_child(_box(Vector3(0.3, 2.3, span), Vector3(edge, 1.15, 0), Color("#42596c")))
	for block: Array in data.cover:
		arena.add_child(_box(Vector3(block[2], 3.6, block[3]), Vector3(block[0], 1.8, block[1]), Color("#c18b5f")))
	for line in range(-20, 21, 5):
		arena.add_child(_box(Vector3(span, 0.01, 0.035), Vector3(0, 0.005, line), Color("#617a73")))
		arena.add_child(_box(Vector3(0.035, 0.01, span), Vector3(line, 0.005, 0), Color("#617a73")))
	zone = MeshInstance3D.new()
	var ring := ImmediateMesh.new()
	var material := StandardMaterial3D.new()
	material.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	material.albedo_color = Color("#ffe06b")
	ring.surface_begin(Mesh.PRIMITIVE_LINES, material)
	for i in range(96):
		for point in [i, i + 1]:
			var angle: float = float(point) * TAU / 96
			ring.surface_add_vertex(Vector3(cos(angle), 0.04, sin(angle)))
	ring.surface_end()
	zone.mesh = ring
	arena.add_child(zone)


func _set_state(next_state: String) -> void:
	if state == next_state:
		return
	state = next_state
	if OS.has_feature("web"):
		JavaScriptBridge.eval(
			'window.parent.document.dispatchEvent(new CustomEvent("battle-royale-state", {detail: %s}))'
			% JSON.stringify(state),
			true
		)


func _render_snapshot(data: Dictionary) -> void:
	_set_state(data.status)
	if state in ["finished", "cancelled", "expired"]:
		Input.mouse_mode = Input.MOUSE_MODE_VISIBLE
		crosshair.hide()
		if state == "finished":
			hud.text = ("Você venceu!" if data.winner == data.me else "Partida encerrada. Outro aluno venceu.")
			hud.text += "\nCartas transferidas: " + ", ".join(data.cards)
		else:
			hud.text = "Lobby expirado. Volte para apostar novamente." if state == "expired" else "Partida cancelada. As cartas foram liberadas."
		return
	if arena == null:
		_build_arena(data)
	if state == "lobby":
		hud.text = "Lobby · %d/%d alunos para começar" % [data.count, data.minimum]
		if data.ready > 0:
			hud.text += "\nComeçando em %d s" % data.ready
		return
	my_id = data.me
	var player: Dictionary = data.players[my_id]
	alive = player.hp > 0
	var radius := float(data.zone)
	zone.scale = Vector3(radius, 1, radius)
	for id: String in data.players:
		if id == my_id and alive:
			continue
		var other: Dictionary = data.players[id]
		if not avatars.has(id):
			avatars[id] = _box(Vector3(0.9, 1.75, 0.9), Vector3.ZERO, Color("#e8a359"))
			arena.add_child(avatars[id])
		avatars[id].position = Vector3(other.x, 0.875, other.z)
		avatars[id].visible = other.hp > 0
	if not alive:
		Input.mouse_mode = Input.MOUSE_MODE_VISIBLE
		crosshair.hide()
		hud.text = "Você foi eliminado. Aguardando o resultado…"
		camera.position = Vector3(0, 29, 29)
		camera.rotation_degrees = Vector3(-45, 0, 0)
		return
	if not initialized_aim:
		yaw = wrapf(float(player.yaw), -PI, PI)
		initialized_aim = true
	camera.position = Vector3(player.x, 1.6, player.z)
	camera.rotation = Vector3(pitch, yaw, 0)
	hud.text = "Vida %d   ·   Munição %d" % [player.hp, player.ammo]
	if Input.mouse_mode != Input.MOUSE_MODE_CAPTURED:
		hud.text += "\nClique na arena · WASD para mover · Mouse para mirar e atirar"
	if Vector2(player.x, player.z).length() > radius:
		hud.text += "\nFora da zona segura"
