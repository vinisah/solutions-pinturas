@echo off
title Solutions Pinturas - Sistema de Logistica
cd /d "%~dp0"

REM ============================================================
REM  Descobre o Python DESTA maquina (sem caminho fixo).
REM  1) py launcher (padrao no Windows)  2) python no PATH
REM  O antigo tinha o caminho de outra maquina (usuario Pichau)
REM  cravado no arquivo, por isso nao rodava aqui.
REM ============================================================
set "PYCMD="
if exist "%~dp0.venv\Scripts\python.exe" set "PYCMD=%~dp0.venv\Scripts\python.exe"
if defined PYCMD goto PYTHON_OK
py -3 --version >nul 2>&1 && set "PYCMD=py -3"
if not defined PYCMD (
  python --version >nul 2>&1 && set "PYCMD=python"
)
if not defined PYCMD goto SEM_PYTHON

:PYTHON_OK

echo.
echo  ================================================
echo   SOLUTIONS PINTURAS - Sistema de Logistica v3
echo   Iniciando servidor local...
echo  ================================================
echo.
echo Pasta:  %CD%
echo Python: %PYCMD%
echo.

REM ============================================================
REM  Garante as dependencias. So instala se estiverem faltando;
REM  se ja existem, nao mexe (nao troca versao, nao usa rede).
REM  Fluxo com goto (sem if-errorlevel aninhado, que le valor
REM  obsoleto dentro de bloco de parenteses no cmd.exe).
REM ============================================================
%PYCMD% -c "import flask, reportlab" >nul 2>&1
if not errorlevel 1 goto RODAR

echo Primeira execucao: instalando dependencias...
echo.
%PYCMD% -m pip install -r requirements.txt
if errorlevel 1 goto FALHA_DEPS
echo.

:RODAR
REM Abre o navegador e sobe o servidor (Ctrl+C encerra).
start "" http://localhost:5000
%PYCMD% app.py
set EC=%errorlevel%

echo.
echo ============================================================
echo Servidor encerrado (codigo %EC%).
if not "%EC%"=="0" echo Se fechou sozinho, veja a mensagem de erro acima.
echo ============================================================
pause
exit /b %EC%

:FALHA_DEPS
echo.
echo ERRO ao instalar dependencias. Veja as mensagens acima.
echo Verifique a conexao com a internet e tente de novo.
pause
exit /b 1

:SEM_PYTHON
echo.
echo ERRO: Python 3 nao encontrado nesta maquina.
echo Instale em https://python.org/downloads e marque
echo "Add Python to PATH" durante a instalacao.
echo.
pause
exit /b 1
