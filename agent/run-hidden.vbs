' Launch monitor collector with zero visible window (Task Scheduler safe).
Option Explicit
Dim shell, cmd
Set shell = CreateObject("WScript.Shell")
cmd = "powershell.exe -NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File ""__INSTALL_DIR__\run.ps1"""
shell.Run cmd, 0, True
