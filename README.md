# gemini-keys

Remap `PgDn` / `PgUp` **hanya saat mengetik di kotak prompt Gemini** di Brave/Firefox
pada Linux Mint Cinnamon (X11).

Perilaku:

- Fokus di kotak prompt Gemini (tab Gemini aktif):
  - `PgDn` → `Shift+Enter` (baris baru)
  - `PgUp` → `Up` (pindah baris ke atas)
- Fokus di halaman Gemini tapi bukan kotak prompt (mis. tombol/body) → `PgUp`/`PgDn` tetap scroll normal.
- Tab/window lain, address bar, atau aplikasi lain → `PgUp`/`PgDn` normal.
- `Ctrl+PgUp` / `Ctrl+PgDn` tidak diambil alih (tetap pindah tab browser).

## Cara deteksi

Daemon memakai dua sumber:

1. **X11**: window aktif harus punya `WM_CLASS` browser yang didukung
   (`brave`, `firefox`, `navigator`, `chromium`, `chrome`) dan judul window
   mengandung `gemini` (case-insensitive).
2. **AT-SPI (`pyatspi`)**: elemen yang sedang fokus harus `STATE_EDITABLE` dan
   berada di dalam ancestor `document web` (halaman web, bukan address bar).

Karena itu aksesibilitas browser harus aktif.

## Konfigurasi browser (sudah dipasang di laptop ini)

- **Brave**: override desktop entry di
  `~/.local/share/applications/brave-browser.desktop` dan
  `~/.local/share/applications/com.brave.Browser.desktop` menambahkan
  `--force-renderer-accessibility` pada semua baris `Exec=`.
- **Firefox**: `~/.config/mozilla/firefox/ayr6evaq.default-release/user.js`
  berisi `user_pref("accessibility.force_disabled", -1);`.

> **Penting:** Brave dan Firefox yang sedang berjalan harus di-restart penuh
> agar aksesibilitas aktif. Tanpa restart, daemon aman (tidak me-remap apa pun,
> `PgUp`/`PgDn` tetap normal).

## Menjalankan

Gunakan **Python sistem** (`/usr/bin/python3`), bukan `uv`, karena daemon
memakai paket apt `python3-xlib` dan `python3-pyatspi`:

```bash
/usr/bin/python3 "/home/siex/Documents/Default Project/gemini-keys/gemini_keys.py"
```

Mode debug / cek kondisi:

```bash
# log detail perubahan window & fokus AT-SPI
/usr/bin/python3 "/home/siex/Documents/Default Project/gemini-keys/gemini_keys.py" --debug

# cek sekali: window aktif + elemen fokus AT-SPI (tanpa grab tombol)
/usr/bin/python3 "/home/siex/Documents/Default Project/gemini-keys/gemini_keys.py" --inspect

# tulis log ke file juga
/usr/bin/python3 "/home/siex/Documents/Default Project/gemini-keys/gemini_keys.py" \
  --log-file "$HOME/.cache/gemini-keys.log"
```

Untuk verifikasi di Gemini asli: aktifkan window Gemini, klik kotak prompt,
lalu jalankan `--inspect` atau jalankan daemon dengan `--debug`. Log akan
menunjukkan `role='entry' ... editable=True in_web=True prompt=True` saat fokus
di kotak prompt.

## Autostart (opsional, belum dipasang)

Buat `~/.config/autostart/gemini-keys.desktop`:

```ini
[Desktop Entry]
Type=Application
Name=Gemini Keys
Exec=/usr/bin/python3 "/home/siex/Documents/Default Project/gemini-keys/gemini_keys.py" --log-file /home/siex/.cache/gemini-keys.log
X-GNOME-Autostart-enabled=true
```

## Batasan

- Khusus X11 (Cinnamon di Linux Mint). Tidak untuk Wayland.
- Deteksi memakai "editable di dalam `document web`". Di halaman Gemini saat ini
  kotak prompt adalah satu-satunya elemen editable tersebut; kalau nanti Gemini
  menambah input editable lain di halaman, daemon juga bisa menganggapnya prompt.
- Browser lain (Chrome/Chromium) didukung oleh daemon, tetapi aksesibilitasnya
  juga harus diaktifkan manual (mis. flag `--force-renderer-accessibility`).
