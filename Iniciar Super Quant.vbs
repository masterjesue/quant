' Iniciar Super Quant.vbs
' Duplo clique inicia o dashboard.py (que ja lanca o Diario/diario_app_classico.py
' sozinho) totalmente em segundo plano -- nenhuma janela de console aparece,
' nem por um instante. Para parar, use "Parar Super Quant.bat" ou o Gerenciador
' de Tarefas (processo "pythonw.exe").
Set objShell = CreateObject("WScript.Shell")

pastaProjeto = "C:\Users\jesue\OneDrive\Documentos\Trade\quant"
pythonwExe = "C:\Users\jesue\AppData\Local\Python\pythoncore-3.14-64\pythonw.exe"
scriptLancador = pastaProjeto & "\iniciar_headless.pyw"

objShell.CurrentDirectory = pastaProjeto
objShell.Run """" & pythonwExe & """ """ & scriptLancador & """", 0, False
