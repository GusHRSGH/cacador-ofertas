' Liga o ouvinte SEM janela (pra colocar na inicialização do Windows).
' O que ele escreve vai pro arquivo data\ouvinte.log
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
pasta = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = pasta
If Not fso.FolderExists(pasta & "\data") Then fso.CreateFolder(pasta & "\data")
sh.Run "cmd /c ouvir.bat escondido >> data\ouvinte.log 2>&1", 0, False
