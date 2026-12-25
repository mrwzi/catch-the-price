Option Explicit

Dim files, shell, folder, command, result, errorFile, message
Set files = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
folder = files.GetParentFolderName(WScript.ScriptFullName)
command = "powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File " & Chr(34) & folder & "\app\launcher_windows.ps1" & Chr(34)
result = shell.Run(command, 0, True)

If result <> 0 Then
    errorFile = shell.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\CatchThePrice\last-error.txt"
    message = "Catch The Price could not start."
    If files.FileExists(errorFile) Then
        Dim stream
        Set stream = files.OpenTextFile(errorFile, 1)
        message = message & vbCrLf & vbCrLf & stream.ReadAll
        stream.Close
    End If
    MsgBox message, vbExclamation, "Catch The Price"
End If
