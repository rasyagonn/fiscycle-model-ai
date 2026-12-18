# Kontrak Fiscycle Water AI 3.1.0

Service lokal memakai port 8003. `GET /health` publik. Endpoint lain memerlukan bearer token server. `/docs` dan `/openapi.json` memberikan skema request. Semua waktu sensor wajib ber-offset, misalnya WIB `+07:00` atau UTC `Z`. Kualitas data dan availability merupakan bagian dari setiap respons.

| Endpoint | Penggunaan |
|---|---|
| `GET /health` | Status store, worker, bundle utama, dan ketersediaan artefak lintasan. |
| `GET /models/status` | Katalog 12 anchor, 160 target lintasan, 15 indikator risiko, unit, digest artefak, dan ID policy. |
| `POST /predict/all?view=grouped` | A/B/C tanpa penyimpanan. Cocok untuk validasi payload dan demo. |
| `POST /predict/anomaly`, `/predict/forecast`, `/predict/risk` | Keluaran masing-masing model. Forecast juga memuat `forecast_trajectory`. |
| `POST /ingest/sensor` | Callback setelah insert sensor di database sumber. HTTP 202 setelah record masuk antrean SQLite. |
| `GET /predictions/latest/{pool_id}` | Hasil tersimpan terbaru untuk kolam dan lane. Lane live menambahkan umur pembacaan pada `delivery_freshness`. |
| `GET /predictions/history/{pool_id}?limit=20` | Riwayat hasil dan timestamp observasi. |
| `GET /monitoring/performance?pool_id=...` | Outcome forecast anchor serta skor risiko yang eligible. |

## Payload dan kompatibilitas

Callback menerima bentuk datar `pool_id`, `sensor_record_id`, `observed_at`, `ph`, `temperature`, `turbidity`, `tds`. Field sensor yang hilang dikirim sebagai `null`. Satuan adalah pH, °C, NTU, ppm. Pengiriman ulang identik mengembalikan `duplicate: true`. Konflik ID atau waktu pada kolam dan lane yang sama mendapat 409. Data terlambat tersimpan dengan status `late` tanpa menulis ulang forecast yang sudah diterbitkan.

Payload stateless memuat `pool_id`, `mode`, dan `readings[]` dengan `created_at` serta keempat parameter. Gunakan `mode=shadow` untuk sensor aktual. Mode `historical_replay` dengan `as_of` memerlukan role riset. Input dan respons historis yang benar-benar dipakai ada di folder demo. [Request replay aktual](reports/intelligence/demo/predict_all_request.json) · [Respons replay aktual](reports/intelligence/demo/predict_all_actual.json)

- `anomaly.parameters.<parameter>` memuat `status`, `current_value`, `previous_value`, `explanation_reason_codes`, `reason_evidence`, `related_sensor_patterns`, dan `recommended_checks`. Kode lama tetap ada pada `reason_codes`. Skor per parameter memakai nilai absolut robust Z ketika dapat dihitung.
- `forecast` tetap memuat +30/+60/+120 dalam array lama, atau berdasarkan parameter dan horizon pada mode grouped. `forecast_trajectory.<parameter>.points` berisi 40 slot terurut. Setiap titik punya waktu UTC/WIB, nilai/null, perubahan, metode, model version, dan label fallback. `summaries["30"|"60"|"120"]` memuat tren, bukti dan crossing pertama pada grid.
- `risk` tetap memakai 15 target. Field tambahan meliputi `indicator_state`, `risk_classification`, `score_components`, penjelasan dan pemeriksaan. `heuristic_indicator` memuat titik prakiraan yang diperiksa, slope, margin, jarak ke ambang, dan kandidat crossing yang pertama. `risk_probability=null`. Token riset dapat mengembalikan skor classifier mentah dengan label berbeda.
- `risk_policy` memuat satu versi, threshold per parameter, serta pengaturan skor yang dipakai. Pertahankan parameter yang tidak tercakup sebagai tidak tersedia. Publikasikan provenance, model version, unit, `observed_at`, dan `delivery_freshness` ke dashboard.

## Integrasi Next.js

1. Petakan kolam yang diotorisasi ke ID sensor dan ID AI yang terdaftar. Ambil histori dari database sumber dengan timestamp asli. Backend melakukan callback atau meneruskan histori via `/predict/all?view=grouped`. Hindari membentuk row sensor baru dari query string dashboard.
2. Teruskan seluruh `anomaly`, `forecast_trajectory`, `risk`, `risk_policy`, unit dan waktu. Jika upstream tidak menjawab, tampilkan status tidak tersedia atau hasil tersimpan yang diberi umur. Jalur perhitungan tetap di service AI.
3. Adaptor referensi menerima respons grouped dan array dari endpoint latest. Adaptor memeriksa ID kolam, versi policy, ambang, serta urutan horizon. Untuk hasil live stale, ia tidak meneruskan grafik forecast atau risiko sebagai informasi terkini. [Adaptor frontend](integration/mapWaterIntelligence.mjs)
4. Untuk Model B, gabungkan histori aktual per kolam dengan `target_at_wib` dari lintasan. Hubungkan nilai terukur dengan garis penuh dan forecast dengan garis putus. Tampilkan batas dari `risk_policy.thresholds`, unit sensor, pilihan 30/60/120, serta crossing dari summary. Gambarkan null sebagai jeda.
5. Untuk A tampilkan alasan, bukti dan langkah periksa dalam panel yang dapat dibuka. Untuk C pakai skor overall, kontributor, cakupan, dan kontribusi komponen. Gunakan hijau untuk rendah, kuning untuk sedang, dan merah untuk tinggi. Untuk stale, hilang, atau invalid, gunakan indikator kualitas data. Status Normal adalah hasil detektor pada data yang tersedia.

Checkout ini berisi AI Service, fixture, dan adaptor. Tim frontend perlu memasang adaptor serta grafik pada aplikasi `fiscycle.com` yang dikelola di repo terpisah. Tes mapping menggunakan JSON FastAPI yang benar-benar dihasilkan oleh rilis ini.
