# Integrasi backend Fiscycle AI Final

1. Simpan pembacaan di database Fiscycle, lalu panggil `POST /ingest/sensor` dari backend atau worker outbox. Gunakan `Authorization: Bearer <FISCYCLE_V3_INGEST_TOKEN>`. Atur `FISCYCLE_V3_ALLOWED_POOLS` sesuai pond yang boleh diakses. Header token tetap di server.
2. Kirim timestamp sumber ISO-8601 dengan `Z` atau offset. Gunakan pH, °C, NTU dan ppm. Gunakan `null` untuk bacaan yang hilang. Cantumkan ID row untuk request idempoten. Bentuk bersarang mendukung field diagnostik. Bentuk datar berikut cocok untuk empat sensor. Timestamp default dapat menjadi identitas jika ID tidak disuplai.

```json
{
  "pool_id": "catfish_control",
  "sensor_record_id": "ID_RECORD_SENSOR",
  "observed_at": "TIMESTAMP_ISO_BER_OFFSET",
  "ph": null,
  "temperature": null,
  "turbidity": null,
  "tds": null
}
```

Nilai contoh di atas adalah skema. Isi dengan pembacaan database yang sebenarnya. `202` berarti record masuk antrean. Pengiriman ulang record yang sama mengembalikan `duplicate: true`. Payload berbeda dengan identitas atau timestamp sama mengembalikan 409. Ulangi 503 melalui outbox. Event out-of-order dipertahankan untuk histori berikutnya tanpa mengubah prediksi yang sudah terbit.

3. Baca `GET /predictions/latest/catfish_control` atau `GET /predictions/history/catfish_control?limit=20` pada lane `live`. `GET /events/anomalies/catfish_control` memberi ID episode yang dapat dipakai backend untuk deduplikasi. `candidate_notification_ids` berarti kandidat review, bukan instruksi mengirim alarm.
4. Jika backend punya change feed yang durable, set `FISCYCLE_V3_SENSOR_FEED_URL` dan `FISCYCLE_V3_SENSOR_FEED_TOKEN`. Feed menerima cursor dan limit lalu memberi `{"items":[...],"next_cursor":"..."}` dari urutan commit. Path ini memakai objek bersarang `pool_id`, `sensor_record_id`, dan `reading` dengan `created_at`. V3 menyimpan cursor setelah semua item tercatat. Belum tersedia kredensial/skema database produksi untuk menguji integrasi tersebut secara live.

## Histori, data quality, dan kebijakan skor

Model terlatih umumnya membutuhkan histori kontinu **60 menit**. Worker membaca hingga sekitar 25 jam untuk fitur harian ketika tersedia. Ia memakai timestamp observasi asli, mengisolasi pond, dan menahan data setelah waktu issue. Aturan asli memutus segmen setelah gap >600 detik dan menandai data live yang terakhir diterima terlambat berdasarkan waktu observasi >600 detik. Pada histori pendek, baseline persistence serta indikator ambang dengan atau tanpa tren tetap tersedia bila input valid. Kalibrasi sensor belum disahkan. Pegang data pengguna berdasarkan `pool_id` yang diotorisasi backend.

Edit salinan `app/water_v3/final_policy.json` dan arahkan `FISCYCLE_FINAL_POLICY` ke salinan tersebut untuk mengonfigurasi ambang riset per pond, bobot, margin serta kategori. Service memberi suffix hash pada versi kebijakan. Threshold yang diubah tetap berlabel unapproved, dan classifier yang tidak lagi cocok beralih ke heuristik. TDS/kekeruhan default hanya berlaku pada pond historis yang ditentukan oleh registry. Perubahan config aktif setelah restart.

Untuk tiap sisi ambang, definisikan `K(d) = clip(1 − d/margin, 0, 1)` dari jarak bertanda ke ambang. Skor dasar adalah `100 × (0,20·K sekarang + 0,55·K proyeksi maksimum + 0,20·K tren + 0,05·variabilitas)`. Proyeksi mengecek titik model B pada atau sebelum horizon dan nilai sekarang. Tren adalah kemiringan regresi linear 30 menit trailing yang mengarah ke ambang, dengan perpindahan maksimum dua margin. Variabilitas menggunakan rentang P90–P10 trailing dengan skala margin dan kedekatan ke ambang. Ini skala rekayasa yang dapat diubah, tanpa penyesuaian terhadap frekuensi kejadian. Crossing memberi lantai skor 70 dan nilai sekarang di luar ambang memberi lantai 85, dengan konfirmasi aktif tiga bacaan kontinu. Level default `low` <40, `moderate` 40–<70, `high` ≥70. Interval eksperimen dapat dipertimbangkan dalam konfigurasi riset, tetapi opsi ini mati pada release. Heuristic memakai cumulative max pada horizon; classifier mentah independen per horizon dan tidak diperlakukan sebagai probabilitas kumulatif.

## Evaluasi, audit, dan penyimpanan

SQLite menampung antrean, prediksi, outcome dan episode. Run satu replika dengan volume persisten dan backup. Forecast dinilai setelah data aktual datang. Risiko dinilai sebagai onset baru dengan snapshot kebijakan dan metode saat issue; indikator ongoing dan overall dengan cakupan sebagian tetap disimpan di response tetapi tidak dinilai sebagai onset penuh. Monitoring memisahkan metode dan versi ambang. Tidak ada pelatihan otomatis.

Registry dan skrip `tools/manage_water_v3.py` tetap tersedia untuk assessment, registrasi, review, promosi shadow dan rollback operator. Skrip `tools/train_water_v3.py` memerlukan `requirements-research.txt`, corpus asli yang diotorisasi, data baru, dan artefak champion sebagai `--previous`. Training ini berjalan offline. Laporan yang dihasilkan tidak akan mempromosikan model secara otomatis.

Contoh nyata, kontrak, dan hasil uji ada di `reports/final-release/`. Sebelum handover cloud, jalankan smoke test HTTPS pada instance terpilih dan verifikasi koneksi ke database sensor yang sebenarnya. Jangan aktifkan akses replay atau token riset pada klien publik.
