# V6.1: ClipPilot logo

Only the look of the web screen changed. Planner, render, QC and delivery are the same files as V6.

- The logo is a real file, `newsedit_core/ui/logo.png`, served by the server at `/logo.png` and used with a plain `<img src="/logo.png">`. No base64 anywhere.
- The header (and the browser tab icon) use the logo's own cream background, `#FEFAEE`, in light and dark mode, so the logo has no visible box around it.
- Page title is now "ClipPilot - Newsroom Edit Intelligence".
- Version number: 6.1.0.
- New test: `test_logo_is_a_real_png_file_not_base64` (tests/test_web.py).
