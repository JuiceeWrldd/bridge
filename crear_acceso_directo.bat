@echo off
cd /d "%~dp0"
rem Crea (o vuelve a crear) el acceso directo "Bridge" en el Escritorio y en el menu Inicio.
where py >nul 2>nul && (py -3 crear_acceso_directo.py) || (python crear_acceso_directo.py)
pause
