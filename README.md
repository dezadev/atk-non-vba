## Aplikasi Web Lokal Penggabung Video & Audio

Repository ini menyediakan aplikasi berbasis **Web Lokal (Offline)** yang berjalan di komputer Windows seperti aplikasi desktop. Saat `video_audio_merger.py` dijalankan, aplikasi otomatis menyalakan server lokal di `127.0.0.1` dan langsung membukanya dengan **PyWebView**, sehingga tampil tanpa address bar browser.

Aplikasi tetap mempertahankan fungsi utama yang sudah ada: menggabungkan video/audio lokal memakai **FFmpeg** dan mengunduh antrian/playlist YouTube memakai **yt-dlp** bila tersedia.

### Struktur Proyek

Kode dipisahkan bertahap agar logika pemrosesan dapat dipelihara tanpa mengubah alur aplikasi yang sudah ada:

- `video_audio_merger.py`: launcher aplikasi, server lokal, dan fallback UI Tkinter untuk kompatibilitas.
- `atk/models.py`: model data bersama untuk media, download, dan pairing.
- `atk/media/`: probe media, pembuatan command FFmpeg, serta aturan pairing per file.
- `atk/downloads/`: pembuatan command dan parsing metadata `yt-dlp`.
- `atk/web/static/`: `index.html`, `style.css`, dan `app.js` untuk UI web lokal.
- `tests/`: test unit untuk logika media, pairing, dan integrasi kompatibilitas launcher.

Pemindahan ini tidak mengubah endpoint, mode default, atau perintah menjalankan aplikasi, sehingga mode gabung media lama tetap berperilaku sama.

### Fitur

- UI web lokal offline tanpa CDN atau aset internet eksternal.
- Server lokal otomatis aktif saat file Python dijalankan.
- Tampilan desktop melalui PyWebView, tanpa address bar browser.
- Mengelola daftar file video dan audio melalui list yang dapat ditambah, dipilih beberapa itemnya, dihapus, dan diacak urutannya.
- Menggabungkan banyak video secara berurutan dan banyak audio secara berurutan menggunakan FFmpeg, termasuk opsi acak agar hasil setiap proses bisa berbeda.
- Mode **Gabung per File** untuk memasangkan setiap video dengan audio pilihannya sendiri. Satu audio dapat digunakan ulang pada beberapa video, dan setiap pasangan menghasilkan file output terpisah.
- Mode penyesuaian durasi:
  - **Durasi terpendek**: hasil berhenti saat audio atau video yang paling pendek selesai.
  - **Ikuti durasi video**: audio baru dipotong atau di-loop otomatis sampai durasi video cukup.
  - **Ikuti durasi audio**: video dipotong atau di-loop otomatis sampai durasi audio cukup.
- Pengaturan volume audio asli video dan audio baru.
- Progress bar saat proses berjalan dan log proses di dalam aplikasi.
- Download playlist YouTube melalui tab **Download YouTube** menggunakan `yt-dlp`, lengkap dengan pemuatan daftar lagu/video satu per satu, list antrian download, dan list item yang sudah terdownload.
- Pilihan download playlist sebagai video MP4 terbaik atau audio MP3 saja.
- Tab **Video Pendek** untuk menganalisis momen dari video YouTube hingga 2 jam menggunakan Gemini (default) atau OpenAI. Pengguna dapat memilih model Gemini Helium, Gemini Neon, atau Gemini Carbon, jumlah klip, dan kata kunci.
- Kandidat klip menampilkan timestamp, skor perkiraan daya tarik, alasan, dan kata kunci yang cocok. Klip vertikal dipotong dan diekspor secara lokal menggunakan FFmpeg.
- API key Gemini/OpenAI disimpan di Windows Credential Manager. Gemini menganalisis URL video YouTube publik langsung; video lokal 360p dipakai untuk pratinjau dan ekspor. Gemini free tier memiliki batas pemakaian dan kebijakan data berbeda dari paid tier.
- Sebelum antrian playlist berjalan, aplikasi memeriksa umur yt-dlp. Versi yang lebih tua dari 90 hari diperbarui ke nightly terbaru (melalui pip untuk instalasi Python, atau mekanisme updater yt-dlp untuk executable mandiri); versi baru diverifikasi sebelum download.

### Mode Aplikasi

Aplikasi dapat dijalankan dalam dua mode:

#### Mode Development

Mode ini mengaktifkan debug PyWebView dan menampilkan log request HTTP server di terminal. Mode ini cocok untuk pengembangan UI atau debugging.

```bash
python video_audio_merger.py --mode development
```

Opsional, jika ingin membuka URL lokal di browser biasa selain jendela PyWebView:

```bash
set ATK_OPEN_BROWSER=1
python video_audio_merger.py --mode development
```

#### Mode Production

Mode ini adalah mode default. Server lokal tetap berjalan otomatis, tetapi debug dimatikan dan aplikasi langsung tampil sebagai jendela desktop PyWebView.

```bash
python video_audio_merger.py
```

Atau eksplisit:

```bash
python video_audio_merger.py --mode production
```

### Prasyarat

1. Install Python 3.14 atau versi lebih baru.
2. Install dependensi Python lokal. Ini juga memasang yt-dlp beserta paket EJS untuk challenge JavaScript YouTube:

```bash
python -m pip install -r requirements.txt
```

3. Install [Deno 2.3](https://docs.deno.com/runtime/getting_started/installation/) atau lebih baru (disarankan), atau [Node.js 22](https://nodejs.org/en/download/) atau lebih baru, lalu pastikan perintahnya tersedia di `PATH`. yt-dlp memerlukan runtime JavaScript dan paket EJS untuk dukungan penuh YouTube.
4. Install FFmpeg dan pastikan perintah berikut bisa dijalankan dari terminal:

```bash
ffmpeg -version
ffprobe -version
```

`ffprobe` digunakan untuk membaca durasi media. Aplikasi tetap bisa berjalan tanpa `ffprobe`, tetapi informasi durasi tidak akan tampil.

5. Untuk memeriksa yt-dlp, jalankan:

```bash
python -m yt_dlp --version
```

Aplikasi menjalankan modul yt-dlp dari Python aktif jika tersedia, lalu memakai executable `yt-dlp` dari `PATH` sebagai fallback.

> Catatan offline: fitur penggabungan file lokal berjalan tanpa koneksi internet. Fitur YouTube tetap membutuhkan koneksi internet saat mengambil metadata atau mengunduh video/audio.

### Cara Menggunakan

Setelah aplikasi terbuka, gunakan tab **Gabung Media** untuk menggabungkan file lokal:

1. Klik **Tambah** pada panel **Daftar Video** lalu pilih satu atau banyak file video.
2. Klik **Tambah** pada panel **Daftar Audio** lalu pilih satu atau banyak file audio.
3. Gunakan **Hapus Terpilih** untuk menghapus beberapa item yang dipilih dari masing-masing list.
4. Gunakan **Acak** pada salah satu list atau **Acak Semua** untuk mengubah urutan video/audio sebelum proses gabung.
5. Tentukan file **Output**.
6. Pilih mode penyesuaian durasi.
7. Atur volume jika diperlukan.
8. Klik **Gabungkan Sekarang** dan pantau progress bar/log sampai proses selesai.

Untuk menggabungkan media satu per satu, gunakan tab **Gabung per File**:

1. Tambahkan video dan audio melalui tab **Gabung Media** seperti biasa; daftar tersebut tetap digunakan juga oleh mode baru.
2. Buka **Gabung per File**. Setiap video akan tampil sebagai satu baris pasangan.
3. Pilih audio untuk setiap video. Audio yang sama dapat dipilih pada beberapa baris.
4. Gunakan **Pasangkan Berdasarkan Urutan** untuk mengisi pasangan awal video 1 → audio 1, video 2 → audio 2, dan seterusnya; ubah pilihan mana pun secara manual bila diperlukan.
5. Pilih **Folder Output**, atur durasi dan volume, lalu klik **Proses Semua Pasangan**.
6. Aplikasi membuat satu file MP4 per video, menggunakan nama seperti `nama_video_gabung_audio.mp4`. Jika nama video berulang, nomor urut ditambahkan agar output tidak saling menimpa.

Gunakan tab **Download YouTube** untuk mengunduh playlist:

1. Tempel URL playlist YouTube pada kolom **URL Playlist**.
2. Klik **Muat Playlist** untuk mengambil daftar lagu/video dari playlist dan menampilkannya satu per satu di list **Antrian Download**.
3. Jika ingin menambahkan satu URL langsung tanpa memuat playlist, klik **Tambah URL**.
4. Gunakan **Hapus Terpilih** untuk membuang item tertentu dari antrian.
5. Pilih folder download lokal.
6. Pilih format **Video MP4 terbaik** atau **Audio MP3 saja**.
7. Klik **Download Antrian** dan pantau log/progress sampai selesai.
8. Item yang selesai diproses akan dipindahkan satu per satu ke list **Sudah Terdownload**.

### Kompatibilitas Darurat

UI Tkinter lama masih tersedia sebagai fallback bila diperlukan:

```bash
python video_audio_merger.py --legacy-tk
```

### Log dan Backup Error

Pilih baris log lalu tekan `Ctrl+C`, atau klik **Salin log** untuk menyalin log yang terlihat; tempel dengan `Ctrl+V`. Jika proses gagal, aplikasi menyimpan seluruh log sesi ke file `.log` bertimestamp di folder `logs` yang dibuat di samping script atau executable aplikasi. Aplikasi mencatat lokasi file backup di panel log setelah penyimpanan berhasil.

### Catatan Output

Aplikasi memakai metode cepat dengan concat demuxer untuk banyak file, `-stream_loop` untuk looping audio/video, dan menyalin stream video (`-c:v copy`) pada semua mode, sehingga video tidak di-encode ulang. Hanya audio output yang di-encode ke `aac` 192 kbps agar kompatibel dengan banyak pemutar video. Mode **Ikuti durasi video** akan me-loop audio bila audio lebih pendek, sedangkan mode **Ikuti durasi audio** akan me-loop video bila video lebih pendek. Pada **Gabung per File**, pasangan diproses satu per satu—bukan banyak FFmpeg sekaligus—agar penggunaan CPU dan memori tetap ringan serta kegagalan satu pasangan tidak menghentikan pasangan berikutnya. Agar mode super cepat tetap stabil, gunakan file video dalam urutan dengan codec/resolusi yang kompatibel. Jika file output sudah ada, opsi **Timpa file output jika sudah ada** dapat dimatikan untuk mencegah overwrite.
