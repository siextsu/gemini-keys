# PLAN — gemini-keys

## Tujuan
Remap `PgDn` → `Shift+Enter` dan `PgUp` → `Up` hanya saat fokus di kotak prompt
Gemini di Brave/Firefox (Linux Mint Cinnamon, X11). Di luar kotak prompt,
`PgUp`/`PgDn` tetap berfungsi normal.

## Progres
- [x] Verifikasi sesi X11, `python3-xlib`, XTEST, `python3-pyatspi`, AT-SPI bus.
- [x] Verifikasi aksesibilitas browser:
  - Brave dengan `--force-renderer-accessibility` mengekspos fokus
    `entry 'Enter a prompt here'`, editable, ancestor `document web`.
  - Firefox dengan `accessibility.force_disabled=-1` juga mengekspos hal sama.
  - Judul window Gemini (Brave/Firefox, termasuk private Firefox) mengandung
    `Gemini`.
- [x] Aktifkan aksesibilitas:
  - Desktop override Brave di `~/.local/share/applications/` (flag
    `--force-renderer-accessibility`).
  - `user.js` Firefox di profil default-release (`accessibility.force_disabled=-1`).
- [x] Implementasi `gemini_keys.py`:
  - Monitor window aktif + perubahan judul via X11 (`_NET_ACTIVE_WINDOW`,
    `_NET_WM_NAME`).
  - Listener fokus AT-SPI di thread utama (GLib/Atspi event loop).
  - Thread X11 untuk grab dinamis `Prior`/`Next` (hanya saat window Gemini +
    fokus editable web) dan injeksi XTEST (`Shift+Return`, `Up`).
  - Fallback `ReplayKeyboard` bila kondisi berubah saat keypress.
  - Mode `--inspect`, `--debug`, `--log-file`; shutdown via SIGINT/SIGTERM.
- [x] Tes terisolasi dengan window browser profil sementara:
  - Brave: fokus prompt → `PgDn` menghasilkan `Enter shift=true`, `PgUp`
    menghasilkan `ArrowUp`, scroll tidak berubah; fokus tombol → `PgDn`
    scroll normal; fokus address bar → grab OFF; judul non-Gemini → scroll normal.
  - Firefox: fokus prompt → `PgDn`/`PgUp` ter-remap; fokus tombol → scroll normal.
  - Sinyal SIGTERM berhenti bersih dan melepas grab.

- [x] Restart penuh Brave dan Firefox pengguna agar aksesibilitas aktif.
- [x] Verifikasi di Gemini asli (Firefox): `--inspect` menunjukkan
  `role='entry' name='Masukkan perintah untuk Gemini' editable=True in_web=True`
  dan daemon masuk `grab=ON`.
- [x] Autostart dipasang di `~/.config/autostart/gemini-keys.desktop`.
- [x] Daemon berjalan saat ini (PID di `/tmp/opencode/gemini_keys.pid`,
  log di `~/.cache/gemini-keys.log`).

## Next step
- [ ] Verifikasi cepat di Brave dengan membuka tab Gemini (opsional).
- [ ] Upload project ke repository GitHub `siextsu/gemini-keys`.
