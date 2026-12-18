# Laporan rilis Fiscycle AI 3.1.0

**Status** · Siap demo lokal dan integrasi staging. Dashboard utama, Docker, host Azure, dan telemetry IoT produksi belum diverifikasi untuk rilis 3.1.0.

| Pemeriksaan | Hasil terukur |
|---|---|
| Regresi Python | 33 tes lulus. Termasuk lintasan dan anchor, crossing lebih awal, policy 8/25, kualitas data, bukti numerik, dan response HTTP. |
| Adaptor dashboard | 3 tes Node lulus memakai respons FastAPI aktual. Termasuk jumlah titik per horizon, id kolam, konsistensi threshold, dan pengendalian payload stale. |
| ZIP dan startup | Preflight kedua bundle, 33 tes Python, 3 tes Node, dan smoke test HTTP dengan 160 slot lulus dari hasil ekstrak ZIP memakai venv uji terisolasi. ZIP berisi source, konfigurasi, kedua bundle, contoh JSON, grafik demo, dan panduan. [Bukti](reports/intelligence/ARCHIVE_VERIFICATION.json) |
| HTTP dan replay | 180 pembacaan historis diputar. 4 status anomali, 12 anchor, 160 titik, dan 15 skor tersedia. 1.354 outcome forecast dan 1.022 outcome risiko tercatat saat verifier lulus. Tidak ada record gagal. Latensi inferensi p95 lokal sekitar 555 ms. |
| Callback dan storage | Ingestion dan query riwayat berhasil. Duplikat identik tidak diproses ulang. Payload konflik menghasilkan 409. Pemulihan episode teramati. |
| Input realtime terkontrol | HTTP mode realtime lulus memakai nilai sensor arsip dengan timestamp digeser untuk uji kontrak. |
| Regresi insiden | Fallback legacy mereproduksi 76/100 pada fixture. Rilis menolak margin 25 pada ambang 8 NTU dan menghasilkan 0 untuk 3 NTU pada policy riset bawaan. |

Validation temporal mencakup 160 target. Skill rata-rata yang dilayani untuk suhu **+18,87%**. Kekeruhan **−0,66%** dengan anchor lama dan persistence pada grid tambahan. pH **−0,13%** dan TDS **+0,05%**. Semua nilai relatif terhadap persistence dan berasal dari benchmark historis satu kolam. Crossing pada kekeruhan dan TDS sering terlewat pada benchmark. Status anomali normal tidak menetapkan bahwa kualitas air aman. Skor risiko tidak terkalibrasi sebagai probabilitas.

Rilis memelihara run lama, melatih artefak lintasan terpisah, dan mempertahankan 12 anchor lama. Integrasi dashboard berupa adaptor dan kontrak karena repo frontend produksi berada di checkout lain. Untuk menutup produksi diperlukan deploy staging, mapping kolam, bukti event asli dan konfigurasi runtime efektif, lalu uji IoT hingga tampilan dengan telemetry yang diotorisasi.

Azure terverifikasi secara baca-saja. Resource group Fiscycle memiliki registry dan managed environment, sementara Container App belum ada di grup tersebut. Deployment memerlukan target staging yang ditetapkan serta konfigurasi secrets dan storage.

[Bukti HTTP](reports/intelligence/demo/http_verification.json) · [Model dan readiness](reports/intelligence/demo/HEALTH_MODELS.json) · [Replay performance](reports/intelligence/demo/replay_performance.json) · [Demo aktual](reports/intelligence/demo/predict_all_actual.json) · [Hasil evaluasi](MODEL_EVALUATION.md)
