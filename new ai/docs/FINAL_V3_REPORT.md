# Fiscycle AI Engine V3 · Laporan final

## 1. Ringkasan eksekutif

**GO untuk demo streaming lokal dan persiapan pilot shadow.** V3 mengonsumsi observasi melalui HTTP, menjalankan worker A/B/C, menyimpan prediksi serta episode, dan menilai prediksi saat data aktual tersedia. Paket ini belum terhubung ke database sensor produksi. Risiko operasional masih dikunci. Tidak ada alarm yang dikirim ke pengguna dari hasil eksperimen.

## 2. Masalah pada V2.1 yang diverifikasi

File `START_WINDOWS.zip`, CSV, bundle, dan manifest beku V2.0/V2.1 diperiksa. Benchmark lama mengonfirmasi suhu sebagai target terkuat, pH 30 menit serta kekeruhan di bawah persistence, dan interval 90% belum mencapai nominal. Model A menghasilkan volume flag yang lebih rendah dari V2.0, dengan pergeseran frekuensi antarperiode. Model C V2.1 memiliki enam target eksperimen dan membatasi skor API pada replay. Episode sebelumnya dihitung dari histori yang dibawa request.

## 3. Perubahan V3

Ditambahkan paket `app/water_v3` yang memakai QA, fitur kausal dan estimator V2.1. V3 menambah penyimpanan event, worker real-time, mode replay/shadow/operational, adapter callback dan polling, evaluasi serta registry. V2.1 tetap memakai entry point dan port sebelumnya. Artefak V3 berada di versi terpisah.

## 4. Data dan kualitas sensor

`data_control.csv` tetap berisi **25.933 observasi, 17 kolom, satu kolam** dari 3 November sampai 11 Desember 2026. Median cadence 126 detik. Ada 491 pH kosong, 13 gap >10 menit, dan 0 duplikat waktu. Timestamp internal UTC dan keluaran WIB. Unit dipastikan oleh tim **pH, °C, NTU, ppm**. Konfirmasi unit tidak memberi bukti kalibrasi sensor. Estimasi langkah data train 0,01 pH, 0,1 °C, 0,02 NTU, dan 1 ppm, sedangkan rangkaian nilai identik berlangsung hingga sekitar 273 menit pada suhu, 711 menit pada kekeruhan, dan 624 menit pada TDS. Median noise pH train berubah dari 1.161 ke 34 mV sekitar transisi 19 November. V3 mempertahankan data train lama untuk forecast dan melabeli onset pH/overall pada rezim sesudah transisi saat fitting. Penyebab fisik perubahan tetap belum dikonfirmasi.

## 5. Ambang dan kebijakan

Registry memisahkan QA fisik, ambang riset, dan ambang operasional disahkan. Di `artifacts/v3.0.0-shadow/threshold_registry.json`, kebijakan `clarias-and-site-excursion-research-v3` berisi:

| Parameter | Ambang riset | Lingkup |
|---|---|---|
| pH | 6,5–8,0 | Rentang dari panduan pembesaran lele dumbo. Strain dan kalibrasi kolam ini belum terverifikasi. [Bank Indonesia](https://www.bi.go.id/id/umkm/pembiayaan/Documents/7a88ae6b82d64bb7a201ce33492e37b8PolaPembiayaanUsahaKecilSyariahBudidayaPembesaranI.pdf#page=36) |
| Suhu | 25–30 °C | Rentang rujukan dalam studi pendederan Sangkuriang yang mengutip SNI. Transfer ke kolam ini belum divalidasi. [Jurnal Riset Akuakultur KKP](https://ejournal-balitbang.kkp.go.id/index.php/jra/article/download/12653/8517#page=16) |
| Kekeruhan | >88,8 NTU | Q95 dari train kolam ini dengan metode ditetapkan sebelum feasibility. Mengukur lonjakan relatif terhadap distribusi historis. FAO memakai transparansi Secchi dalam konteks pengelolaan kolam; nilainya tidak dikonversi menjadi NTU. [FAO](https://www.fao.org/fishery/static/FAO_Training/FAO_Training/General/x6709e/x6709e02.htm) |
| TDS | >506 ppm | Q95 yang dihitung dari train untuk excursion setempat. Kalibrasi, komposisi padatan, serta dampak biologis tidak diketahui. [Panduan parameter EPA](https://19january2025snapshot.epa.gov/sites/default/files/documents/nps_monitoring_guide_may_2016-combined_plain.pdf#page=129) |

Ambang fisik mencakup pH 0–14, sentinel suhu −127/0 dan nilai TDS atau kekeruhan negatif. Ambang eksperimen V3 menyimpan rentang dan sumber, dengan approval `RESEARCH_ONLY_UNAPPROVED`. Tidak ada ambang operasional yang disahkan. Feed tidak menjalankan aktuator atau diagnosis.

## 6. Model A

| Benchmark lama | V2.0 | V2.1 | V3 |
|---|---:|---:|---:|
| Flag per tanggal WIB teramati | 294,33 | 105,83 | 105,83 |
| Episode gabungan per hari | — | 3,50 | 3,50 |
| Kandidat notifikasi per hari | — | 5,83 | 5,83 |

V3 mempertahankan detector V2.1 yang menggabungkan rule, deviasi robust dan Isolation Forest. Perubahan utama adalah episode persisten per pond dan kategori, konfirmasi, hysteresis, cooldown, pemulihan, eskalasi, serta deduplikasi dengan ID stabil. Data usang tidak dihitung sebagai bukti pulih. Benchmark offline memiliki 21 episode gabungan dan median durasi 25,20 menit. Pada potongan replay yang memuat pola 6 Desember, worker mencatat satu episode terkonfirmasi dan pulih serta satu kandidat notifikasi. State, deduplikasi dan recovery diuji bersama restart dan request bersamaan. Ground truth operasi belum tersedia sehingga precision, recall, dan false-positive rate A belum dapat dihitung. Penyimpanan review manual tersedia.

## 7. Model B

Perbandingan memakai benchmark **yang sudah pernah dilihat**, pada pasangan yang sama dengan V2.1. Kandidat targeted mencakup persistence, drift, median, ridge shrinkage, HGB residual dengan/tanpa TDS, dan model dua tahap perubahan/magnitudo. Pemilihan memakai tiga fold perkembangan, tanpa penalaan dari benchmark. Kandidat dua tahap tidak cukup konsisten mengalahkan persistence. Kandidat konservatif terpilih kembali ke konfigurasi V2.1 pada seluruh target. Suhu dipertahankan dari bundle beku. Tidak ada klaim kenaikan performa B atas V2.1.

| Parameter | Menit | Metode V3 | MAE V2.0 | MAE V2.1/V3 | MAE persistence | Skill V2.0 → V3 | Coverage V3 | n | Status |
|---|---:|---|---:|---:|---:|---:|---:|---:|---|
| pH | 30 | HGB residual | 0,104 | 0,109 | 0,104 | 0 → −5,10% | 83,90% | 3.844 | experimental |
| pH | 60 | Persistence | 0,180 | 0,180 | 0,180 | 0 → 0% | 84,23% | 3.830 | baseline_only |
| pH | 120 | Persistence | 0,300 | 0,300 | 0,300 | 0 → 0% | 84,94% | 3.799 | baseline_only |
| Suhu | 30 | HGB residual | 0,152 | 0,125 | 0,143 | −6,13 → +12,92% | 81,87% | 3.844 | experimental |
| Suhu | 60 | HGB residual | 0,257 | 0,206 | 0,270 | +4,63 → +23,53% | 72,72% | 3.830 | experimental |
| Suhu | 120 | HGB residual | 0,478 | 0,353 | 0,487 | +1,70 → +27,44% | 69,76% | 3.799 | experimental |
| Kekeruhan | 30 | Median | 1,650 | 1,846 | 1,650 | 0 → −11,87% | 77,24% | 3.844 | baseline_only |
| Kekeruhan | 60 | Median | 2,305 | 2,495 | 2,305 | 0 → −8,25% | 72,61% | 3.830 | baseline_only |
| Kekeruhan | 120 | Median | 3,343 | 3,552 | 3,343 | 0 → −6,26% | 63,28% | 3.799 | baseline_only |
| TDS | 30 | Persistence | 3,884 | 3,884 | 3,884 | 0 → 0% | 62,23% | 3.844 | baseline_only |
| TDS | 60 | Persistence | 6,897 | 6,897 | 6,897 | 0 → 0% | 57,02% | 3.830 | baseline_only |
| TDS | 120 | HGB residual | 12,209 | 11,948 | 12,209 | 0 → +2,13% | 50,91% | 3.799 | experimental |

`forecast_benchmark.csv` memuat pasangan eligible, MAE/RMSE/R², median AE, bias, persistence MAE, lebar dan cakupan pita, serta stable/changing. Kondisi tanpa error persistence mengembalikan skill `null`. Interval tetap `experimental`. Semua target berada di bawah nominal 90%, sehingga ketidakpastian pada spike dan drift masih menjadi kendala. Fitur TDS dipakai pada suhu 120 menit sesuai pilihan V2.1. Kandidat yang menguji TDS pada pH 30 menit tidak menggantikan spesifikasi tanpa TDS. Pada histori pendek, layanan memakai fallback persistence yang diberi label. Bacaan invalid, stale atau domain asing mengembalikan nilai kosong dengan alasan.

## 8. Model C

V3 menilai **15 target**. Tujuh Random Forest terpilih untuk shadow dan dua target memilih proximity rule berdasarkan selection, setelah pembandingan Logistic Regression, Random Forest, historical rate, proximity/trend dan forecast grid. Overall dilatih langsung pada onset gabungan empat definisi riset. Positif memerlukan onset valid yang dapat dikonfirmasi; negatif memerlukan coverage lengkap dari keempat parameter; kondisi aktif dan tidak jelas disensor. Keluaran merupakan **joint research excursion**, tanpa mengasumsikan probabilitas antarparameter independen. Begitu ada episode aktif, keluaran untuk onset baru ditahan.

| Target | Menit | Metode | Cluster benchmark | Precision V2.1 → V3 | Recall V3 | PR-AUC V3 | Lead median (menit) | Status |
|---|---:|---|---:|---:|---:|---:|---:|---|
| pH | 30 | Proximity | 9 | 0,104 → 0,307 | 0,793 | 0,480 | 29,40 | experimental |
| pH | 60 | Proximity | 9 | 0,219 → 0,172 | 0,834 | 0,483 | 58,79 | experimental |
| pH | 120 | RF | 9 | 0,144 → 0,144 | 0,655 | 0,199 | 115,50 | experimental |
| Suhu | 30 | RF | 6 | 0,651 → 0,000 | 0,000 | 0,611 | — | experimental |
| Suhu | 60 | RF | 6 | 0,696 → 0,696 | 0,522 | 0,648 | 58,80 | experimental |
| Suhu | 120 | RF | 6 | 0,719 → 0,719 | 0,599 | 0,542 | 119,70 | experimental |
| Kekeruhan | 30 | — | 1 | — | — | — | — | insufficient_data |
| Kekeruhan | 60 | — | 1 | — | — | — | — | insufficient_data |
| Kekeruhan | 120 | — | 1 | — | — | — | — | insufficient_data |
| TDS | 30 | — | 1 | — | — | — | — | insufficient_data |
| TDS | 60 | — | 1 | — | — | — | — | insufficient_data |
| TDS | 120 | — | 1 | — | — | — | — | insufficient_data |
| Overall | 30 | RF joint | 7 | — → 1,000 | 0,011 | 0,363 | 6,30 | experimental |
| Overall | 60 | RF joint | 7 | — → 0,978 | 0,259 | 0,489 | 55,66 | experimental |
| Overall | 120 | RF joint | 7 | — → 1,000 | 0,069 | 0,653 | 80,85 | experimental |

Kekeruhan dan TDS memiliki **0 cluster pada selection dan kalibrasi**. V3 tidak mengubah ambang untuk menambah label. Pada suhu 30 menit, decision threshold yang dipilih di blok development tidak menangkap positif di benchmark, meski ranking skor masih memberi PR-AUC 0,611. Overall memiliki recall rendah, sehingga precision tinggi dari sedikit peringatan tidak cukup untuk operasional. Kalibrasi pH/overall 4 cluster dan suhu 3, di bawah minimum 5 untuk kandidat sigmoid. Isotonic juga belum layak. `risk_benchmark.json` berisi confusion matrix, F1, ROC-AUC, PR-AUC, lead time, event recall, evaluasi baseline serta diagnostik Brier skor mentah. Brier probabilitas dan semua probabilitas API tetap `null`. Titik grid forecast dapat melewatkan pelanggaran antar timestamp. Skor per horizon belum bermakna sebagai probabilitas kumulatif.

## 9. Matriks kesiapan

| Komponen | Software | Readiness model | Penggunaan |
|---|---|---|---|
| A | Episode persisten teruji | experimental | Review anomali, tanpa alarm keselamatan. |
| B | 12/12 target tersedia dengan guard | 5 experimental, 7 baseline_only | Shadow satu kolam. Suhu kandidat uji prospektif. |
| C | 15 status, 9 keluaran riset, 6 abstain | 9 experimental, 6 insufficient_data | Replay atau shadow dengan peran riset. |
| Operasional | Gate aktif menahan keluaran risiko | unavailable | Perlu ambang sah, kalibrasi, uji prospektif dan otorisasi. |
| Lintas kolam | API mengisolasi pond | unavailable untuk model trained | Perlu dataset validasi transfer. |

## 10. Arsitektur real-time

Backend sensor mengirim callback sesudah commit atau menyediakan change feed berbasis cursor. Ingress menyimpan record dan antrean. Worker mengambil histori per pond hingga origin, terbatas pada informasi yang sudah diterima saat issue. A/B/C berjalan dalam transaksi bersama state dan prediksi. Worker mengevaluasi outcome yang jatuh tempo. Histori replay terisolasi dari live, memakai jam observasi. Lane live memakai jam server. `shadow` menarik skor riset tanpa mengirim alarm. `operational` secara eksplisit menahan skor dan probabilitas risiko.

## 11. Integrasi database

Route aplikasi yang dapat diperiksa memperbarui seed di memori. Belum tersedia schema, akses ataupun credentials database sensor produksi untuk tes. V3 memakai adapter HTTP yang dapat dikonfigurasi dan SQLite untuk ledger AI pada satu node. Tabel observasi, prediksi, target, evaluasi, episode, review, registry dan cursor dibuat aditif oleh `schema.sql`. Database sensor milik aplikasi tetap authoritative. Antrean memiliki rekaman durable, ID/observasi unik per lane/pond, konflik 409, dan retry SQLite. Late arrival tidak menulis ulang prediksi yang sudah diterbitkan. Otorisasi pond, role ingest/riset, batas ukuran request dan rate limit diberlakukan. Docker dan gateway membutuhkan secret, storage persisten dan TLS.

## 12. Evaluasi dan monitoring terus-menerus

Forecast dicocokkan pada ±90 detik dengan continuity dan validitas yang sama. Risk mengevaluasi onset berdasarkan snapshot kebijakan dan waktu terbit prediksi. Onset sebelum publikasi karena telat antre tidak dihitung sebagai early warning. Buffer menunggu waktu konfirmasi dan kedatangan data; outcome tak lengkap diberi status unknown. Monitoring 1/7/30 hari memuat MAE, RMSE, bias, skill terhadap persistence yang dibekukan, cakupan interval, frekuensi episode, data quality, latency, dan metrik risk berbasis skor. Monitor pergeseran membandingkan input dan distribusi output model aktif pada 24 jam terakhir dengan tujuh hari sebelumnya. Pergeseran distribusi dilaporkan terpisah dari degradasi error.

## 13. Retraining dan registry

Assessment memeriksa volume data live setelah cutoff, evaluasi yang telah matang dan skill. Training challenger dilakukan offline, hanya dari data baru yang cukup, dengan blok waktu untuk fit/selection/calibration/evaluation. Event replay dikecualikan dari ekspor/assessment live. Promosi shadow membutuhkan calon terdaftar, hash konsisten, hasil prospektif pada 12 target, perbandingan champion, checklist ilmiah/teknis, dan reviewer bernama. Rollback memilih model terdahulu lalu restart. Pipeline baru belum melakukan retraining berbasis data produksi karena tidak ada data sesudah cutoff yang tersedia.

## 14. Dokumentasi API

Enam route `/health`, `/models/status` dan `/predict/*` dipertahankan. V3 menambah ingestion, latest/history prediction, event list, performance, drift, registry, dan status retraining. Pemanggilan `/predict/*` bersifat stateless; gunakan `/ingest/sensor` untuk penyimpanan. Lihat [OpenAPI V3](OPENAPI_V3.json) dan [contoh callback](WATER_V3.md#hubungkan-database-sensor-yang-sudah-ada).

## 15. Bukti pengujian

**22 tes otomatis lulus** untuk V2.0/V2.1 dan V3. Verifikasi mencakup request bearer, serialisasi unit, mode shadow/operasional, model nyata, DB error 503, event restart, pond isolation, idempotency, eval timestamp, polling melalui feed uji loopback, dan aturan registry. Runtime Python 3.13.3 dan `pip check` lulus. Peringatan deprecation NumPy/joblib dan TestClient tercatat.

Replay aktual lewat Uvicorn pada dua potongan CSV memproses 140 dan 125 observasi. Run pertama dilanjutkan dari file SQLite yang sama setelah koreksi query monitoring, dengan data ulang dideduplikasi. Run kedua membuktikan satu episode recovered. Pada run konfigurasi rilis, **125 observasi berhasil**, **698 evaluasi forecast** dan **54 evaluasi skor risiko** tersedia saat snapshot, dengan **p95 inferensi 293 ms** dan **0 gagal**. Ini latency bagian inferensi pada replay laptop, belum termasuk waktu antrean atau latensi jaringan cloud. Bukti `stream_replay_release.json` memuat hasil aktual. Pengujian live clock dengan histori fixture membuktikan skor shadow tersimpan. Hasil angka ilmiah hanya dari benchmark dan replay CSV asli.

## 16. Deployment readiness

`Dockerfile.v3` memuat bundle checksummed, berjalan non-root dan satu worker, menyimpan state ke volume, dan memiliki healthcheck. V3 memakai SQLite rollback journal pada satu host untuk kompatibilitas runtime lokal. Scale-out memerlukan ledger/locking teruji dari backend bersama. Docker Engine tidak tersedia; build Linux, konektivitas cloud, kapasitas beban dan integrasi produksi belum diuji. Tidak ada perubahan resource eksternal.

## 17. File baru atau berubah

- `app/water_v3/{model,risk,forecasting,engine,storage,registry,adapters,api}.py` dan `schema.sql`.
- `tools/train_water_v3.py`, `tools/replay_water_v3.py`, `tools/manage_water_v3.py`.
- `tests/test_water_v3.py`, `docs/OPENAPI_V3.json`, `docs/WATER_V3.md`, dan laporan ini.
- `Dockerfile.v3`, `env.v3.example`, `START_V3_WINDOWS.cmd`, allowlist Docker dan petunjuk README.
- `artifacts/v3.0.0-shadow/` untuk bundle, freeze, registry ambang, hasil benchmark/development dan bukti streaming.

## 18. Instalasi dan eksekusi

Gunakan Python 3.13.3 dan launcher port 8003. Buat dua token berbeda dan aktifkan replay hanya pada instance demo. Ikuti [panduan startup, replay, deployment, dan retraining](WATER_V3.md). Perintah training awal adalah `.venv\Scripts\python.exe tools/train_water_v3.py --output .cache/v3-reproduction` dari folder `new ai` sesudah instal `requirements-research.txt`.

## 19. Pekerjaan yang masih terblokir

Tim backend perlu memetakan schema atau memberi kontrak callback/feed dan kredensial melalui secret manager. Kalibrasi sensor dan peninjauan manusia atas anomali masih dibutuhkan. Data baru yang belum dilihat diperlukan untuk evaluasi prospektif. Unit NTU/ppm sudah dikonfirmasi, tetapi jumlah kejadian independen tetap menghambat enam classifier. Seluruh skor risiko membutuhkan bukti kalibrasi dan persetujuan ambang sebelum dianggap probabilitas operasional.

## 20. Keputusan produk akhir

V3 dapat dipakai untuk **demo streaming dan uji integrasi shadow**. Forecast suhu adalah prioritas untuk tes prospektif. Penjualan sebagai peringatan budidaya yang tervalidasi, alarm otomatis, klaim lintas kolam atau penggantian produksi masih **NO-GO**.
