# Battle Royale do iClass

O minigame é independente dos eventos escolares. O aluno abre **Battle Royale**
no menu, escolhe uma carta disponível e entra na arena pelo navegador. A reserva
bloqueia venda, presente, aposta e participação em fluxos que consomem a carta.
O iClass também rejeita cartas de ofertas de troca pendentes.

## Exportar e executar

Na raiz do repositório, com Godot 4.7 e os templates Web da mesma versão:

```powershell
godot --headless --path games/battle-royale/godot --export-release Web
python manage.py migrate
python manage.py runserver
```

O preset usa GDScript, Compatibility, WebGL 2 e WebAssembly single-thread.
O export local fica em `godot/export/web/` e é ignorado pelo Git. Gere-o na
implantação e inclua os arquivos no diretório indicado pelo preset. A página
autenticada serve o cliente na mesma origem com MIME de WebAssembly e suporte
a gzip. Execute o iClass por ASGI com lifespan habilitado e suporte a WebSocket
no servidor e no proxy. Em produção, use HTTPS/WSS, preserve o cabeçalho
`Origin` e encaminhe os cabeçalhos de host e protocolo corretamente.

Mantenha o mesmo `DJANGO_SECRET_KEY` entre processos e reinícios para preservar
as sessões Django e permitir a reconexão.

## Regras e recuperação

- Há um lobby global. `BATTLE_ROYALE_MIN_PLAYERS` tem piso de cinco e
  `BATTLE_ROYALE_CAPACITY` tem padrão de 12. O início exige cinco segundos
  consecutivos com o mínimo de alunos conectados.
- Sair do lobby libera a carta imediatamente. Uma inscrição sem comunicação
  expira após 30 segundos. Ao iniciar, apenas os alunos presentes entram na
  partida. O lobby tem duração máxima de três minutos.
- Durante a partida, o jogador tem 20 segundos para reconectar. Após esse prazo,
  perde por ausência. O servidor limita o movimento e a cadência, resolve
  colisões e impactos e aplica dano fora da zona segura.
- O último sobrevivente recebe o conjunto de cartas, incluindo a própria.
  Se todos forem eliminados juntos ou se o limite de três minutos vencer
  com vários sobreviventes, as cartas voltam a ficar disponíveis para os donos.
- Participantes, estado, prazos e reservas ficam no banco. O processo ASGI
  reavalia prazos mesmo sem conexões. Após um reinício, a rodada retoma a partir
  do estado persistido, aplicando os prazos de reconexão já decorridos.

## Rede e latência

Lobby, apostas e tickets usam HTTPS com sessão e CSRF do Django. Só o gameplay
passa por `/battle-royale/ws/`, um WebSocket RFC 6455 separado do Socket.IO. O
primeiro quadro envia um ticket de 30 segundos, descartável e vinculado à
origem, à sessão e à partida. Cada aluno tem uma conexão ativa por partida. Os demais quadros enviam
movimento, mira e disparo.
O servidor mantém a autoridade sobre a simulação e sobre o prêmio.

A simulação e o envio de comandos operam a cerca de 10 Hz. Em condições ideais,
uma entrada pode esperar até cerca de 100 ms pelo próximo passo da simulação,
além do tempo de rede, processamento e renderização. WebSocket usa TCP e perdas
podem atrasar quadros subsequentes. WebRTC foi considerado para reduzir esse
efeito, mas exigiria sinalização e um endpoint WebRTC autoritativo no servidor.
Este protótipo usa WebSocket para aproveitar a infraestrutura ASGI do iClass.

- [Exportação Web do Godot](https://docs.godotengine.org/en/stable/tutorials/export/exporting_for_web.html)
- [WebSocket no Godot](https://docs.godotengine.org/en/stable/tutorials/networking/websocket.html)
- [WebRTC no Godot](https://docs.godotengine.org/en/stable/tutorials/networking/webrtc.html)

## Verificação

```powershell
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test plataforma.test_battle_royale
```
