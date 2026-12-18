# Fiscycle AI Engine 3.0.0 Final

Paket API Water Quality berisi Model A (anomali), B (forecast 12 target), dan C (15 indikator risiko riset). Unit pH, °C, NTU, dan ppm. Bundle V3 yang sudah dilatih dipakai langsung. Tidak ada pelatihan ketika startup atau saat observasi masuk.

## Mulai di Windows

1. Ekstrak `FISCYCLE_AI_FINAL.zip` ke folder lokal lalu klik `START_FISCYCLE_AI.cmd`. Launcher memerlukan Python **3.13 64-bit** dan akses PyPI saat pemasangan pertama. Dependensi dipasang ke `.venv`, lalu launcher memeriksa bundle serta konfigurasi ambang.
2. Buka [Swagger](http://127.0.0.1:8003/docs) atau [health](http://127.0.0.1:8003/health). Tunggu hingga `ready: true`.
3. Untuk Swagger, buka `.cache/final-local-secrets.json` dan gunakan token riset pada **Authorize**. File itu dibuat lokal oleh launcher apabila token belum diatur. Jangan masukkan token ke browser aplikasi utama, Git, atau chat.

Alternatif PowerShell dari folder hasil ekstrak:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe tools/launch_final.py
```

Untuk memeriksa instalasi saja, jalankan `tools/launch_final.py --check` dengan Python venv. Tekan **Ctrl+C** untuk menutup service.

## Coba inferensi dan replay aktual

Gunakan `POST /predict/all?view=grouped` dengan [contoh request aktual](reports/final-release/predict_all_request.json). [Respons aktual](reports/final-release/predict_all_actual.json) memuat 4 status anomali, 12 forecast, dan 15 skor risiko. Request menggunakan `historical_replay` dengan timestamp ber-offset. Versi legacy endpoint tetap memakai array supaya integrasi V3 lama bisa membaca hasilnya.

Untuk mengulangi tes HTTP dari terminal kedua, sambil service demo aktif:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-test.txt
.\.venv\Scripts\python.exe tools/verify_final_http.py --output .cache/my-final-verification
```

`tools/verify_final_http.py` memakai 180 baris aktual dalam `examples/replay_sample.csv`, mengirimkannya berurutan, memverifikasi deduplikasi dan menunggu outcome yang memenuhi syarat. Pemrosesan antrean dan evaluasi dapat memakan beberapa menit. Untuk tes baru tanpa histori lama, set `FISCYCLE_V3_DB` ke file SQLite demo baru sebelum startup. Dataset training penuh tetap terpisah. Sampel dan respons ini untuk verifikasi internal.

| Endpoint | Fungsi |
|---|---|
| `GET /health`, `GET /models/status` | Cek kesiapan worker dan bundle, serta daftar target. |
| `POST /predict/anomaly`, `/predict/forecast`, `/predict/risk` | Uji domain dari histori yang dikirim caller. |
| `POST /predict/all?view=grouped` | Semua keluaran per parameter dan horizon. Bisa juga memakai array legacy. |
| `POST /ingest/sensor` | Simpan bacaan baru untuk worker. Perlu token ingest. |
| `GET /predictions/latest/{pool_id}`, `/predictions/history/{pool_id}` | Hasil worker yang sudah tersimpan. |
| `GET /events/anomalies/{pool_id}` | Episode terkonfirmasi dan status recovery. |
| `GET /monitoring/performance`, `/monitoring/drift` | Evaluasi dengan actual dan monitor distribusi. |
| `GET /models/versions`, `/retraining/status` | Registry model dan kebijakan pembaruan. |

Lihat [OpenAPI](reports/final-release/openapi.json), [panduan backend](docs/BACKEND_FINAL.md), [matriks verifikasi](reports/final-release/FUNCTIONAL_MATRIX.md), dan [contoh skor saat bacaan melampaui ambang riset](reports/final-release/risk_excursions_actual.json).

## Cara membaca output

- **Anomali** memakai `normal`, `warning`, `anomaly`, `invalid_data`, atau `insufficient_data`. `parameters` dan `reason_codes` memberi alasan per sensor. `score` Isolation Forest adalah skor deviasi. Episode persisten hanya berasal dari worker ingestion.
- **Forecast** mengembalikan nilai saat ini, angka prakiraan, metode, waktu issue/target dan readiness. Forecast dari model terlatih, baseline statistik terpilih, serta fallback diberi label berbeda. Pada histori pendek, pond baru, atau model opsional gagal, nilai terakhir dipakai ketika bacaan masih segar dan valid. Pita interval yang sebelumnya undercoverage ditahan sebagai `null`. Point forecast tetap tersedia.
- **Risiko** memakai indikator 0–100. `heuristic` menggabungkan ambang, forecast dan histori. `raw_classifier_score` berasal dari kelas positif model terlatih, diskalakan ke 0–100 dan hanya tersedia dengan token riset ketika kebijakan serta input sesuai. Peringkat antara kedua metode tidak langsung setara. `risk_probability` selalu `null` di release ini. `active_violation` menandai rentetan di luar ambang riset yang sudah terkonfirmasi, dengan lingkup yang eksplisit pada response. Observasi di luar ambang langsung ditandai untuk pemeriksaan, meski konfirmasi episode belum cukup. Overall memakai maksimum indikator per parameter yang tercakup dan menampilkan kontributor tertinggi; cakupan sebagian selalu ditandai. Output overall classifier lama, bila tersedia, tetap berada di field `classifier` untuk token riset.

## Deployment dengan Docker

```powershell
Copy-Item env.example .env
# Isi dua secret yang berbeda di .env. Nonaktifkan replay untuk instance backend.
docker build -t fiscycle-ai:3.0.0-final .
docker volume create fiscycle-ai-state
docker run --rm --env-file .env -p 127.0.0.1:8003:8003 -v fiscycle-ai-state:/var/lib/fiscycle fiscycle-ai:3.0.0-final
```

Untuk hosting, gunakan satu node dan volume persisten yang bisa ditulis UID `10001`, HTTPS dari gateway, dan allowlist pond. Simpan SQLite di volume instalasi. Worker dan storage siap ketika `/health` mengembalikan 200. Jika bundle gagal diverifikasi, `/health` memberi 503 dan `service_available` menunjukkan apakah jalur aturan dan persistence masih berjalan. Status ini membantu operator membedakan layanan berjalan dari bundle lengkap. Build Docker dan koneksi cloud belum diverifikasi di lingkungan lokal ini.

## Batas penggunaan

**Ready untuk integrasi dan demo shadow.** Akurasi forecast tetap sama dengan bundle V3, termasuk kekeruhan yang pernah kalah dari persistence. Ambang riset belum disahkan sebagai ambang budidaya. Kekeruhan dan TDS memakai ambang statistik khusus `catfish_control` sebesar 88,8 NTU dan 506 ppm. Heuristic release belum memiliki validasi prospektif atau kalibrasi probabilitas. Pond baru memerlukan ambang riset sendiri untuk keluaran C. Database produksi perlu disambungkan oleh tim backend. Tidak ada deployment cloud dalam rilis ini.
