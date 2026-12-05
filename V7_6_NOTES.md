# ClipPilot 7.6 - Mac and Windows grouped

## What changed
- **Mac/** holds every `.command` launcher and the Mac install guide. **Windows/** holds every `.bat` launcher, `windows_tools.py` and the Windows install guide. The project root keeps only the program, documents and `START_HERE.txt`.
- The launchers still work the same: each one steps up one folder to the program before it starts (`cd ..`), and the `.bat` files call `Windows\windows_tools.py`. `windows_tools.py` now treats the folder above it as the project folder.
- Messages that tell people which launcher to run now name the folder (`Mac/INSTALL_AND_START.command`, `Windows\START_LOCAL.bat`).
- `APPLY_BRAND.py` renames files inside `Mac/` and `Windows/` too. Version 7.5.0 -> **7.6.0**.

## Checked
The launcher tests, the tools tests and the web tests pass on Linux. Starting the server by double-click on a real Mac or Windows computer is NOT tested here.

## Not done
- The two install PDFs still describe the old file locations (they say to double-click files in the main folder). Remake them.
- Older V*_NOTES.md files keep the old paths.
