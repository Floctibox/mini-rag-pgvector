@echo off
cd /d "%~dp0"
if not exist .env (
  echo Il manque le fichier .env : copie .env.example en .env et choisis un mot de passe.
  pause
  exit /b 1
)
docker compose up -d --wait
if errorlevel 1 (
  echo Docker ne repond pas : ouvre Docker Desktop, attends qu'il soit pret, puis relance.
  pause
  exit /b 1
)
if not exist .venv (
  echo Creation de l'environnement virtuel .venv...
  python -m venv .venv
)
call .venv\Scripts\activate.bat
echo Installation des paquets...
python -m pip install --upgrade pip
pip install -r requirements.txt
echo Lancement du benchmark : il reprend ou il s'etait arrete...
python -m v2.base_demo
if errorlevel 1 (
  echo La base demo n'a pas pu etre creee.
  pause
  exit /b 1
)
python -m v2.benchmark
pause
