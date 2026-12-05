# Battle Royale do iClass

Este diretório prepara o projeto do minigame independente de eventos. O cliente
3D será feito em Godot e poderá ser exportado para navegador e aberto pelo
iClass. A integração com login, lobby, aposta e resultado ficará no backend do
iClass.

## Estrutura

- `godot/`: projeto Godot 4 em GDScript.
- `godot/assets/models/`: modelos 3D de personagens, armas, cenário e objetos.
- `godot/assets/materials/`, `textures/`, `audio/` e `animations/`: materiais
  e recursos visuais/sonoros.
- `godot/scenes/`: arena, jogador, armas e interface.
- `godot/scripts/`: rede, jogador, partida e interface.
- `godot/export/web/`: destino local dos arquivos exportados para navegador.
- `integration/PROMPT_INTEGRAR_COM_ICLASS.txt`: prompt com requisitos e plano
  para uma futura integração.

Abra `godot/project.godot` no Godot 4. O projeto usa GDScript e o renderizador
Compatibility, necessário para exportação web do Godot 4. Ainda não há gameplay
implementado; a cena inicial é apenas um ponto de partida.

## Fluxo de partida previsto

O aluno autenticado escolhe e aposta uma carta no lobby. A partida só começa
quando houver pelo menos cinco alunos. A carta fica reservada durante o jogo;
no encerramento, o vencedor recebe todas as cartas apostadas. A partida não é
um evento escolar e não usa pontos de evento.

Consulte o prompt de integração antes de implementar autenticação, rede ou
transferência das cartas.
