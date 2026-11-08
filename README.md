# iClass

Projeto Django para atividades de sala de aula.

## Preparação (Windows / PowerShell)

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

O ambiente virtual `.venv` e o banco local SQLite não são versionados.
