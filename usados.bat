@echo off
rem Usados em Maringa: Facebook Marketplace e OLX pelo SEU navegador.
rem 1a vez:  usados.bat login   (abre o navegador pra voce entrar nas contas)
rem Depois:  dois cliques aqui (fica rodando; Ctrl+C ou fechar a janela para)
chcp 65001 >nul
cd /d "%~dp0"
if not exist data mkdir data
where py >nul 2>nul && (set "PY=py") || (set "PY=python")
%PY% -c "import playwright" 2>nul || %PY% -m pip install playwright
if /i "%1"=="login" (
  %PY% -m cacador.usados --login
) else (
  %PY% -m cacador.usados
)
pause
