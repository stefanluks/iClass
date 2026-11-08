# iClass — atividades gamificadas

Base em Django para turmas, atividades, revisão de respostas, pontuação e
coleção/troca de cartas sobre programação. O desenvolvimento usa SQLite.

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
  uma resposta. A correção é feita pelo professor responsável pela turma.
- Pontos e resultados são calculados no servidor. Uma resposta aprovada só
  credita pontos uma vez; valores enviados pelo navegador são ignorados.
- Cada aluno pode girar uma vez por liberação e turma. A carta é sorteada no
  servidor e a cor não pode ser escolhida pelo aluno: A/B/C recebem cores
  aleatórias, S é prateada e S+ é dourada.
- Ofertas de troca ficam pendentes até o destinatário aceitar. A propriedade
  das duas cartas só muda após a validação da oferta no servidor.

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
pontuação, sorteios e cores definidos no servidor, limite de um giro por
liberação, acesso a cartas de colegas e aceitação segura de trocas.
