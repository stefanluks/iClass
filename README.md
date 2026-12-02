# iClass

O iClass é uma plataforma educacional gamificada para apoiar o aprendizado de
programação. Professores podem organizar turmas e atividades, acompanhar as
respostas dos alunos e oferecer pontos, moedas e cartas colecionáveis como
recompensa. Os alunos podem participar das turmas, acompanhar seu progresso,
abrir pacotes de cartas com pontos e usar moedas para comprar itens cadastrados
pelos professores. Professores podem cadastrar cartas individuais ou criar
packs com coleções inteiras, além de itens com imagens JPG,
PNG ou WEBP de até 8 MB; os uploads são armazenados em `media/`.

Professores também podem criar eventos especiais, exibidos em destaque dourado
para os alunos de suas turmas. Cada grupo envia um documento PDF ou DOCX de até
200 MB e identifica os integrantes, inclusive alunos de outras turmas. O
professor define a pontuação máxima e pode aprovar ou reprovar cada entrega;
quando aprovada, a nota é concedida a todos os integrantes do grupo.

Eventos especiais também podem ser criados como minigame Caça aos cristais.
O professor abre o lobby, define 5, 10 ou 15 minutos e inicia a partida; cada
aluno entra usando uma carta de raridade C. O jogo em tempo real usa Socket.IO
e precisa ser servido por ASGI. Para desenvolvimento, rode as migrações e use
`uvicorn iClass.asgi:application --reload` em vez de iniciar somente o WSGI.

Antes de iniciar, atualize as dependencias: `python -m pip install -r requirements.txt`.
O comando `python manage.py runserver` do projeto foi adaptado para usar ASGI e
Socket.IO; tambem pode iniciar direto com `uvicorn iClass.asgi:application --reload`.
