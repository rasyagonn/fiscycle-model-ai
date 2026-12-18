# Evaluasi model 3.1.0

## Dataset dan metode

Dataset sensor empat parameter terbaru yang dapat diakses dan diverifikasi adalah `data_control.csv` dengan **25.933 observasi** dari satu kolam, 3 November sampai 11 Desember 2026. Salinan dalam ZIP terdahulu berisi byte dan jumlah observasi yang sama. CSV kolam lama memiliki skema yang berbeda dan tidak memiliki TDS. Dataset eksternal dengan skema lain tidak digabungkan. SHA-256 dataset dan versi artefak ada di [manifest lintasan](artifacts/trajectory-v1/freeze.json).

Model lintasan memilih metode per parameter dan lead-time menggunakan tiga fold expanding window pada **22.043 observasi development**. Setiap blok dipisahkan sebelum membentuk lag, rolling window dan label. Target dipasangkan berdasarkan waktu aktual dengan toleransi 90 detik serta pembatas gap 600 detik. HGB memakai sub-sampling origin 1 dari 4 saat fit dan fitur lama yang dihitung secara kausal. Validasi dan test memakai semua origin yang eligible. Kandidatnya persistence, median 30 menit, direct lead-time conditioned HistGradientBoosting, dan regresi multi-output Ridge. Pilihan harus mencapai rata-rata penurunan MAE ≥2% atas persistence pada development dan unggul pada setidaknya dua dari tiga fold.

Artefak baru ditulis dan dikunci sebelum menjalankan inferensi pada **3.890 observasi benchmark Desember 2026**. Periode itu telah dipakai untuk mengevaluasi V3 sebelumnya. Tidak ada holdout baru pada kolam lain. Skor skill adalah 100 × (1 − MAE model / MAE persistence).

## Model B · Hasil benchmark

| Parameter | Skill rata-rata 40 target untuk kandidat awal | Skill 40 target setelah keputusan rilis | Metode rilis di luar anchor |
|---|---:|---:|---|
| pH | −0,13% | −0,13% | Persistence pada 37 lead-time. |
| Suhu | +18,87% | +18,87% | HGB langsung pada 32 lead-time. Persistence pada lima lead-time lain. |
| Kekeruhan | −9,78% | −0,66% | Persistence pada 37 lead-time. Median tidak dipromosikan setelah melemah di benchmark. |
| TDS | +0,05% | +0,05% | Persistence pada 37 lead-time. |

Ketiga anchor legacy per parameter dipertahankan beserta metode asli. Benchmark setelah non-promosi median kekeruhan adalah diagnostik dengan data yang sama. MAE, RMSE, bias, ukuran pasangan, metode dan skill masing-masing dari 160 target tersedia pada CSV. [Validasi per fold](reports/intelligence/forecast/rolling_validation.csv) · [Hasil awal](reports/intelligence/forecast/test_per_horizon.csv) · [Hasil metode yang dilayani](reports/intelligence/forecast/served_test_per_horizon.csv)

Evaluasi crossing menilai apakah **ada** titik forecast 3 menit yang melampaui ambang sebelum atau pada batas horizon. Perbandingan memakai origin dengan pembacaan awal dalam rentang serta seluruh pasangan aktual yang lengkap pada grid. Positif adalah pelampauan ambang riset pada grid, tanpa definisi episode biologis. Seluruh 12 kombinasi menyimpan TP/FP/FN/TN. Stabilitas diringkas dengan median variasi total lintasan antar titik dibanding pengukuran pada grid yang sama. Perbedaan metode di sekitar anchor dapat menghasilkan perubahan arah pada segmen tetangga. [Hasil crossing](reports/intelligence/forecast/served_test_path_crossing.csv) · [Statistik stabilitas](reports/intelligence/forecast/served_summary.json)

## Model A dan C

Model A memakai detektor V3 beku dan menambahkan bukti numerik serta aturan peninjauan fluktuasi dan deviasi bertahan. Uji fungsional mencakup perubahan mendadak pada dua sensor, invalid, missing, histori pendek, dan staleness. Dataset belum punya label insiden independen untuk menghitung precision, recall, akurasi atau F1. Skor absolut robust Z dihitung hanya saat referensi histori tersedia. Deviasi antarparameter ditampilkan sebagai observasi pada interval yang sama. Nilai feature attribution siap diperluas bila metode yang sah tersedia.

Model C diuji terhadap crossing lebih awal walau titik akhir kembali ke rentang, jumlah komponen yang sama dengan skor, penurunan cakupan karena missing, dan maksimum empat parameter. Pelanggaran terkonfirmasi memerlukan tiga bacaan kontinu di luar sisi ambang yang sama. Score level adalah kategori indikator. Kalibrasi probabilitas dan interval forecast belum memadai. Monitor replay menyimpan hitungan outcome yang memenuhi syarat, termasuk alarm riset dan event yang dapat diamati. Kinerja peristiwa langka di satu kolam belum bisa digeneralisasi. [Hasil replay](reports/intelligence/demo/replay_performance.json)
