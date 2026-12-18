# Verifikasi Fiscycle AI Engine 3.0.0 Final

## Hasil fungsional

| Komponen | Hasil uji lokal |
|---|---|
| Model A | Empat parameter, status keseluruhan, deteksi kelompok, recovery, dan deduplikasi lulus. |
| Model B | Dua belas forecast numerik lulus, termasuk lima target HistGradientBoosting residual, tiga median, dan empat persistence. Fallback persistence diuji. |
| Model C | Lima belas skor valid dalam rentang 0–100. Enam target TDS dan kekeruhan diisi dengan heuristik. Indikator overall mengambil skor maksimum parameter yang tercakup. |
| Ingest dan evaluasi | 180 observasi historis aktual diputar berurutan melalui HTTP. Worker mencatat 1.344 outcome forecast dan 1.013 outcome indikator risiko. Waktu inferensi p95 di mesin uji 300,86 ms. |
| Restart | Worker lokal melanjutkan pemrosesan di SQLite yang sama. Kirim ulang identik tidak menggandakan hasil. Payload berbeda pada ID yang sama ditolak dengan HTTP 409. |
| Otomatis | 27 tes lulus di workspace dan di virtual environment baru dari hasil ekstrak ZIP pada Python 3.13.3. `pip check` dan preflight launcher lulus. |
| ZIP di Windows | Launcher membuka API dan Swagger. Request tanpa token mendapat 401. Forecast dan skor risiko sama dengan contoh yang disertakan. Proses berhenti dengan benar. |

[Matriks lengkap](FUNCTIONAL_MATRIX.md) mencatat metode, angka hasil dan status tiap target. [Respons aktual](predict_all_actual.json) menunjukkan seluruh keluaran dalam satu panggilan. Pada dua [sampel terpisah](risk_excursions_actual.json) dari data aktual, kekeruhan 96,52 NTU menghasilkan skor 95,32 dan TDS 617 ppm menghasilkan skor 95,31 untuk setiap horizon. Keduanya melewati ambang riset masing-masing.

Uji replay dari ZIP sempat mencapai batas 120 detik pada proses pengujian tambahan. Setelah restart dengan SQLite yang sama, 180 observasi selesai diproses. Uji ZIP mencatat 1.320 outcome forecast dan 984 outcome risiko pada saat verifikasi mencapai seluruh 15 kombinasi risiko. Jumlah outcome kedua run diambil saat kondisi lulus pertama kali terpenuhi. [Hasil uji ZIP](archive_http_verification.json)

## Artefak dan batas penggunaan

- Rilis memakai bundle terlatih dan preprocessing V3 yang sudah ada. Arsip referensi lokal bernama `START_V3_WINDOWS.zip`. Artefak bundle diverifikasi terhadap freeze manifest dan tidak dilatih ulang.
- Data replay adalah potongan 180 observasi dari `data_control.csv`. Uji input realtime memakai nilai historis dengan jam pengujian yang digeser. Database dan sensor produksi belum tersambung.
- Keluaran risiko adalah indikator heuristik atau keluaran mentah classifier untuk riset. Probabilitas tetap `null` karena kalibrasi belum memadai.
- Ambang kekeruhan 88,8 NTU dan TDS 506 ppm berasal dari distribusi train pada lokasi riset. Akurasi model per lokasi belum tervalidasi secara prospektif. Kekeruhan pernah kalah dari persistence pada evaluasi V3.
- Image Docker disiapkan. Docker belum tersedia di mesin uji dan deployment cloud belum dijalankan.
