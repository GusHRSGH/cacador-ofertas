@echo off
rem Ouvinte do Caçador: responde seus comandos do Telegram na hora.
rem Dois cliques aqui (janela aberta) ou via iniciar_escondido.vbs (sem janela).
chcp 65001 >nul
cd /d "%~dp0"
if not exist data mkdir data
where py >nul 2>nul && (set "PY=py") || (set "PY=python")
%PY% -m cacador.ouvinte
if /i not "%1"=="escondido" pause
