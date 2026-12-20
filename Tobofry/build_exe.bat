@echo off
REM Build Tobofry.exe on your own Windows PC (Python 3.10+ from python.org required).
REM Tobofry - created by Dr. Gurumurthy
cd /d "%~dp0"
python -m pip install -r requirements.txt pyinstaller
REM Research dictionary (downloads free word lists once; skipped sources are listed, the build goes on)
if not exist tobofry\data\research_dict.db.gz python tools\build_research_dict.py --out tobofry\data\research_dict.db.gz
python make_version_file.py version_info.txt
python -m PyInstaller --noconfirm --onefile --windowed --name Tobofry ^
  --icon assets/tobofry.ico --version-file version_info.txt ^
  --add-data "tobofry/core/default_prompt.md;tobofry/core" ^
  --add-data "tobofry/core/prompt_tobofry_master.md;tobofry/core" ^
  --add-data "assets;assets" --add-data "tobofry/data;tobofry/data" --collect-data spellchecker --hidden-import nltk.corpus.reader.wordnet ^
  --collect-data docx --collect-data pptx --hidden-import keyring.backends.Windows ^
  --exclude-module PySide6.QtWebEngineCore --exclude-module PySide6.Qt3DCore run_tobofry.py
echo Done: dist\Tobofry.exe  (auto-update works only for builds made by the GitHub workflow)
pause
