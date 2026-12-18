# Demo Fiscycle AI 3.1.0

## Demo 3 menit

1. Jalankan `START_FISCYCLE_AI.cmd`. Di Swagger, buka `GET /health` lalu `GET /models/status` dengan token riset. Tunjukkan dua bundle yang terverifikasi dan 160 target lintasan.
2. Kirim `POST /predict/all?view=grouped` memakai request historis. Tampilkan waktu observasi, asal replay, status per sensor, angka sebelumnya, perubahan per menit dan pemeriksaan yang tersedia. [Request demo](reports/intelligence/demo/predict_all_request.json)
3. Tampilkan garis data aktual dan lintasan sampai +120 menit. Pilih +30, +60, dan +120 untuk menunjukkan bahwa forecast utama masih sama dengan kontrak sebelumnya. Perlihatkan label model, median, atau persistence pada titik yang dipilih. [Grafik demo](reports/intelligence/demo/DEMO_FORECAST.png)
4. Tampilkan skor tiap sensor dan overall. Buka `heuristic_indicator` untuk melihat ambang, jumlah titik yang dinilai, tren dan kontribusi. Skor classifier riset, jika tersedia untuk token yang dipakai, memiliki labelnya sendiri. [JSON demo aktual](reports/intelligence/demo/predict_all_actual.json)
5. Ulangi replay streaming dengan `tools/verify_intelligence.py`. Script memanggil ingest, membaca hasil worker dan riwayat, serta memeriksa deduplikasi dan outcome ketika pembacaan berikutnya masuk. [Ringkasan replay teruji](reports/intelligence/demo/http_verification.json)

## Bukti yang dibawa saat presentasi

| Pertanyaan | Bukti yang ditampilkan |
|---|---|
| Apa yang sedang terjadi? | `observed_at`, status kualitas data dan empat nilai terkini. |
| Mengapa kondisi ditandai? | `reason_evidence` berisi angka dan interval aktual, serta `related_sensor_patterns`. |
| Apa prakiraannya? | `forecast_trajectory` dan metode setiap titik. |
| Apa yang mendorong risiko? | Ambang policy, jarak, crossing pertama, dan komponen skor. |
| Apa yang perlu diperiksa? | `recommended_checks`, kemudian bandingkan dengan pembacaan berikutnya. |

Data historis didemokan sebagai replay. Tes callback yang memakai jam yang digeser diberi label terpisah. Tampilkan sumber data dan status rilis ini pada slide **siap demo lokal dan staging**. Gunakan distribusi dataset dan benchmark satu kolam untuk menjelaskan batas generalisasi.
