' Cubby desktop launcher for Windows: starts the PowerShell helper hidden (no console window).
Option Explicit
Dim fso, shell, root, helper, cmd
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
root = fso.GetParentFolderName(fso.GetParentFolderName(WScript.ScriptFullName))
helper = root & "\launchers\desktop-launcher.ps1"
cmd = "powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File """ & helper & """"
shell.Run cmd, 0, False