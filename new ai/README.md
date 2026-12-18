# Fiscycle Water AI Engine V2.1

Rilis 3.1.0 tersedia di [panduan Fiscycle AI Intelligence](README_INTELLIGENCE.md) dan paket `FISCYCLE_AI_INTELLIGENCE_3.1.0.zip`. Instruksi V2.1 di bawah untuk reproduksi versi lama.

**Versi terbaru untuk streaming adalah [Water V3 Shadow](docs/WATER_V3.md)** dengan launcher `START_V3_WINDOWS.cmd` pada port 8003. Panduan di bawah tetap untuk reproduksi dan fallback V2.1 pada port 8002.

Paket mandiri untuk `data/data_control.csv`, 25.933 observasi kolam `catfish_control`. Launcher memakai bundle V2.1 dalam `artifacts/v2.1.0-optimized/`. Port default **8002**. V2.0 dan evaluasi aslinya tersedia sebagai pembanding di `artifacts/` dan `reports/`.

| Model | Isi paket | Status |
|---|---|---|
| **A · Anomali** | Aturan QA, dua Isolation Forest dan episode terkonfirmasi | Eksperimen. Flag dan episode untuk review sensor. |
| **B · Forecast** | Lima model HistGradientBoosting residual, tiga median dan empat persistence | Demo riset. Suhu unggul di benchmark lama; pH 30 menit dan kekeruhan memburuk. |
| **C · Risiko** | Enam Random Forest eksperimental untuk pH/suhu dan sembilan target unavailable | Riset replay dengan opt-in. Probabilitas tetap `null` karena jumlah episode kalibrasi di bawah syarat. |

## Isi folder

| Lokasi | Isi |
|---|---|
| `app/water_v2/` | API FastAPI, aturan sensor, pengolahan waktu dan fitur, serta pelabelan risiko. |
| `artifacts/v2.1.0-optimized/` | Bundle A/B/C, manifest freeze, perbandingan, tabel pilihan model, kelayakan risiko, dan hasil HTTP V2.1. |
| `data/` | Salinan lokal CSV sumber untuk riset dan replay. SHA-256 tercatat dalam manifest freeze. |
| `reports/` | Audit data, tabel metrik, ablation, file prediksi dan grafik. |
| `tools/`, `tests/` | Reproduksi training dan holdout, visualisasi, contoh klien smoke test, serta tes otomatis. |
| `Dockerfile`, `requirements.txt`, `.env.example` | Berkas untuk menjalankan bundle yang disertakan di container. |

## Coba di Windows

Klik dua kali `START_WINDOWS.cmd`. Launcher memakai Python 3.13 dan memasang dependensi ke `.venv` milik folder ini. Tunggu server aktif lalu buka [Swagger](http://127.0.0.1:8002/docs) atau [health](http://127.0.0.1:8002/health). Tekan **Ctrl+C** untuk menghentikan server.

Cara manual dari folder `new ai`:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:FISCYCLE_WATER_V2_ARTIFACTS = (Resolve-Path artifacts/v2.1.0-optimized).Path
.\.venv\Scripts\python.exe -m uvicorn app.water_v2.api:app --host 127.0.0.1 --port 8002 --workers 1
```

| Endpoint | Fungsi |
|---|---|
| `GET /health` | Kesiapan bundle. |
| `GET /models/status` | Status, metode, dan ketersediaan setiap model. |
| `POST /predict/anomaly` | QA, flag dan skor anomali. |
| `POST /predict/forecast` | Prakiraan 12 parameter/horizon. |
| `POST /predict/risk` | Kesiapan 15 target risiko dan alasan abstain. |
| `POST /predict/all` | Ketiganya lewat satu request. |

Untuk mencoba semua model dengan histori asli, jalankan di terminal kedua dari `new ai`:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-research.txt
.\.venv\Scripts\python.exe tools/water_v2_smoke.py --csv data/data_control.csv --run artifacts/v2.1.0-optimized
```

Smoke test menyusun payload replay dari CSV sampai timestamp origin dan mencocokkan 12 forecast dengan hasil holdout. Untuk integrasi, backend dapat mengirim payload dengan `pool_id`, `mode`, `as_of` untuk replay, dan `readings` berisi array bacaan dengan waktu ber-offset. Endpoint Swagger menampilkan skema lengkap. API memakai UTC secara internal dan menyediakan timestamp WIB.

## Siapkan deployment

Gunakan folder `new ai` sebagai build context. Docker menyalin kode runtime, lock dependensi, dan dua file artifact. `.dockerignore` membatasi konteks sehingga CSV, laporan, cache dan `.env` tidak ikut image. Bila paket diambil lewat Git, distribusikan `artifacts/bundle.joblib` secara terpisah melalui penyimpanan yang disetujui. File tersebut memang diabaikan Git.

```powershell
Copy-Item .env.example .env
# Isi FISCYCLE_AI_SERVICE_TOKEN dengan token kuat milik tim sebelum menjalankan container.
docker build -t fiscycle-water-v2:2.0.0-experimental .
docker run --rm --env-file .env -p 127.0.0.1:8002:8002 fiscycle-water-v2:2.0.0-experimental
```

Backend mengirim `Authorization: Bearer <token>` untuk endpoint selain `/health`. Kontrak tersedia di [OpenAPI V2.1](docs/OPENAPI_V21.json). Untuk hosting gunakan HTTPS, set port target `8002` atau variabel `PORT` sesuai platform, dan simpan token di secret platform. Runtime `requirements.txt` sudah mencakup estimator scikit-learn yang dipakai. Gunakan bundle joblib dari sumber tepercaya. Mulai uji kapasitas dengan satu worker CPU, alokasi awal 2 vCPU dan RAM 2 GiB, lalu ukur penggunaan pada histori dan concurrency yang ditargetkan. Evaluasi lokal menggunakan satu worker; angka kapasitas tersebut adalah usulan untuk uji beban.

Set `FISCYCLE_WATER_V2_ENABLE_RESEARCH_RISK=1` hanya untuk sesi riset replay. `research_score` adalah skor mentah. Backend dapat memakai `event_id` untuk deduplikasi lintas request dengan histori yang menyertakan awal episode. Untuk rollback lokal, set `FISCYCLE_WATER_V2_ARTIFACTS` ke `artifacts/`. Untuk membangun image lama, gunakan `--build-arg MODEL_DIR=artifacts`.

## Reproduksi model

Gunakan Python 3.13.3 dengan lock riset. Jalankan dari `new ai`. Ganti nama keluaran bila mengulang run supaya hasil beku lama tetap ada.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-research.txt
New-Item -ItemType Directory -Path .cache -Force | Out-Null
.\.venv\Scripts\python.exe tools/optimize_water_v21.py develop --csv data/data_control.csv --output .cache/repro-v21-01
.\.venv\Scripts\python.exe tools/optimize_water_v21.py benchmark --csv data/data_control.csv --output .cache/repro-v21-01
.\.venv\Scripts\python.exe tools/review_water_v21.py --run .cache/repro-v21-01
.\.venv\Scripts\python.exe -m pytest tests -q --basetemp .cache/pytest-v21
```

Lihat [laporan final V2.1](docs/FINAL_OPTIMIZATION_REPORT.md) untuk hasil, keterbatasan dan prosedur evaluasi prospektif. [Laporan teknis V2.0](docs/TECHNICAL_REPORT.md) menyimpan hasil awal.
