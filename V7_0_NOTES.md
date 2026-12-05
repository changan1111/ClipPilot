# ClipPilot 7.0 - Windows support

ClipPilot now installs and runs on Windows 10 and 11 as well as on a Mac. Same program, same screens, same settings file format.
Two installation guides: INSTALL_ClipPilot_7_0_Mac.pdf and INSTALL_ClipPilot_7_0_Windows.pdf.

## What was added
- **INSTALL_AND_START.bat, START_NETWORK_SERVER.bat, START_LOCAL.bat, MANAGE_USERS.bat, CREATE_USERS.bat, STOP_CLIPPILOT.bat.** They only find Python
  (3.11 or newer, installed with winget if missing) and call **windows_tools.py**, which does what the .command files do on a Mac: ffmpeg via winget,
  the private environment (.venv), the packages and the two optional extras, the settings, the first login (password copied to the clipboard),
  the Firewall rule (when it has permission), the machine check, Chrome, and the server.
- **Certificate without openssl.** Windows has no openssl program, so the certificate is made with the `cryptography` package (listed in
  requirements.txt for Windows only). Macs still use openssl as before. Same certificate contents (localhost, this machine, its network addresses).
- **Windows paths.** Pasted paths such as C:\Footage\a.mp4, \\NAS\share\a.mp4 and quoted "Copy as path" text are accepted; smb:// links become \\server\share.
  The screens show folder hints for both kinds of path. A sound-check result now names a clip from any path.
- **File chooser** on Windows: the standard Open dialog (PowerShell). **Open timeline** starts the program set for .fcpxml (Final Cut Pro on a Mac).
- **Default folders** on Windows: Videos, Desktop and Downloads for media; C:\Users\you\ClipPilot\PLAYOUT_INBOX and EXPORT_STAGE (the Desktop is often on OneDrive).
- **UTF-8** everywhere on Windows (the .bat files and the launcher), so a character can never stop the program on a legacy console.
- Screens say "Open timeline" and "Timeline file (.fcpxml)" when the server is not a Mac, and the startup banner and the doctor now say CLIPPILOT and the right version.
- Wording that said "this Mac" is now "this computer" where it applies to both.

## Not changed
Mac installation (INSTALL_AND_START.command and the other .command files) works as before. Editing logic is unchanged.

## NOT CHECKED - read this
Everything here was tested on **Linux only**: the certificate route without openssl, the path functions, the default folders, windows_tools.py
(environment, settings, users, server start, pages served), and the screens' path handling. **No .bat file has been run on Windows**, and neither has
the Firewall step, the clipboard copy, the PowerShell file dialog, winget installs, certificate trust on a PC, MXF delivery to a share, or opening a timeline.
Final Cut Pro is Mac-only; whether another editing program opens the .fcpxml is untested.
