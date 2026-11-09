# iClass — atividades gamificadas

Base em Django para turmas, atividades, revisão de respostas, pontuação e
coleção de cartas sobre programação. O desenvolvimento usa SQLite.

## Preparação (Windows / PowerShell)

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Abra `http://127.0.0.1:8000/`. As cartas iniciais são carregadas pela migração
do aplicativo. Para cadastrar um professor, entre no `/admin/`, crie a conta e
defina seu perfil como **Professor**. O cadastro público cria somente contas de
aluno; estudantes não podem promover a própria conta.

Configure o interpretador do VS Code para `.venv\Scripts\python.exe`. O banco
`db.sqlite3`, arquivos `.env` e o ambiente virtual ficam fora do Git.

## Regras principais

- Professores criam turmas e atividades; só estudantes inscritos podem enviar
  uma resposta. Ao criar a atividade, o professor define se a resposta será
  texto, imagem (JPG/PNG/WEBP) ou documento (PDF/DOCX). Arquivos têm limite de
  15 MB e só podem ser acessados pelo aluno autor e pelo professor da turma.
  A correção é feita pelo professor responsável pela turma.
- Pontos e resultados são calculados no servidor. Uma resposta aprovada só
  credita pontos uma vez; valores enviados pelo navegador são ignorados.
- Alunos abrem pacotes na Coleção por 1 ponto cada. A carta é sorteada no
  servidor e a cor não pode ser escolhida pelo aluno: A/B/C recebem cores
  aleatórias, S é prateada e S+ é dourada. Professores adicionam cartas ao
  catálogo, que fica disponível para todos os pacotes.
- As artes das cinco cartas iniciais são recortadas em `plataforma/static/cartas`
  e vinculadas às definições pelo campo de imagem; cartas sem arte cadastrada
  continuam usando a apresentação textual.
- Alunos podem presentear colegas de uma turma em comum. A busca de destinatários
  só exibe colegas dessas turmas; o servidor valida a propriedade e registra a
  transferência da carta.
- Cada usuário pode editar seu nome de usuário e e-mail e escolher um ícone de
  perfil, exibido na navegação, no ranking e nas listas de turma.

## Segurança e produção

Use um segredo próprio e uma lista restrita de hosts fora do desenvolvimento:

```powershell
$env:DJANGO_SECRET_KEY = "<segredo forte e privado>"
$env:DJANGO_DEBUG = "false"
$env:DJANGO_ALLOWED_HOSTS = "seu-dominio.example"
```

Em produção, use HTTPS, banco de dados e armazenamento adequados, faça backups
e revise `python manage.py check --deploy`. A ativação de HSTS para subdomínios
e preload depende de confirmar que todos eles servem exclusivamente por HTTPS.
Não reutilize credenciais de desenvolvimento.

## Testes de segurança

Execute na `.venv`:

```powershell
python manage.py test
```

A suíte cobre permissões de aluno/professor, adulteração e duplicação de
pontuação, sorteios e cores definidos no servidor, abertura de pacotes com
pontos, acesso à coleção e envio seguro de presentes.
