# Fiscycle AI Engine V2.1 · Laporan final

## 1. Ringkasan eksekutif

**GO untuk demo riset lokal. NO-GO untuk alarm budidaya dan penggantian model produksi.** V2.1 telah dilatih, dibekukan, dan diuji dari `new ai`. Pada benchmark lama, suhu membaik di tiga horizon, sedangkan pH 30 menit dan seluruh horizon kekeruhan memburuk. Model A mengelompokkan flag menjadi episode review. Model C memuat enam classifier awal untuk onset pelanggaran rentang riset; probabilitas ditahan karena data kalibrasi tidak cukup.

## 2. Audit implementasi awal

`app.zip`, data lokal, bundle dan `freeze.json` V2.0, serta tabel test dan bukti smoke lama diperiksa. Hash file kunci tetap identik dengan ZIP. Hasil awal suhu terhadap persistence adalah −6,13%, +4,63%, +1,70%. Hasil awal A pada blok kalibrasi dan benchmark lama adalah 145,25 serta 294,33 flag/baris per tanggal WIB yang teramati. Lima belas target risiko lama merupakan abstain. V2.0 masih bisa dimuat dari `artifacts/` melalui API yang sama.

## 3. Data dan kualitas sensor

Ada 25.933 observasi, 17 kolom dan satu `catfish_control` (3 November–11 Desember 2026). Median cadence 126 detik, 491 pH kosong, 13 gap >10 menit dan 0 duplikat waktu. UTC dan WIB konsisten. Dari train, kuantil 10% selisih sensor nonzero adalah 0,01 pH, 0,1 suhu, 0,02 kekeruhan, dan 1 TDS. Ini karakter kuantisasi data, bukan spesifikasi atau resolusi laboratorium. Rentetan identik ≥60 menit muncul pada 2.511 baris suhu, 3.851 kekeruhan, dan 5.823 TDS. Rentetan terpanjang berturut-turut sekitar 273, 711, dan 624 menit. Bertahan di kode yang sama bisa berasal dari resolusi sensor atau kondisi stabil.

Perubahan sekitar 19 November 13.00 WIB terbaca pada pH, tegangan, dan noise. Median noise sebelum/sesudahnya 1.161 dan 34 mV pada train. Data awal tetap masuk model umum. Pembanding `later` hanya menyaring origin setelah transisi. Sebagian fitur trailing pada awal periode masih berasal dari histori sebelum cutoff ketika tersedia pada waktu origin. pH Model C memakai label setelah cutoff yang sama. Penyebab perubahan perangkat/kolam tidak dapat dikonfirmasi. Tidak ditemukan firmware atau catatan kalibrasi yang dapat mengubah dugaan skala TDS/kekeruhan menjadi satuan terverifikasi. Lihat `data_audit.json`, `measurement_resolution.json` dan `regime_and_temporal_review.csv`.

## 4. Riset ambang

| Parameter | Jenis | Nilai | Konteks dan batas |
|---|---|---|---|
| pH | Validitas fisik | 0–14 | QA dasar terhadap nilai tak masuk akal pada domain ini. |
| pH | Rentang kerja eksperimen | 6,5–8,0 | Panduan pembesaran lele dumbo. Spesies, strain dan kalibrasi kolam logger belum dikonfirmasi. [Dokumen Bank Indonesia](https://www.bi.go.id/id/umkm/pembiayaan/Documents/7a88ae6b82d64bb7a201ce33492e37b8PolaPembiayaanUsahaKecilSyariahBudidayaPembesaranI.pdf#page=36) |
| Suhu | Rentang kerja eksperimen | 25–30 °C | Kisaran yang dipakai studi lele dan dirujuk ke SNI 6484.3:2014 dalam artikel. Skala °C masuk akal dari data, tanpa log spesifikasi/kalibrasi sensor ini. [Jurnal Riset Akuakultur, KKP](https://ejournal-balitbang.kkp.go.id/index.php/jra/article/download/12653/8517#page=16) |
| Kekeruhan/TDS | Validitas fisik dasar | Nilai negatif ditandai | Unit logger belum terverifikasi. Ambang rekomendasi, peringatan, dan kritis belum tersedia. |

BSN memisahkan konteks pembesaran bioflok pada SNI 6484-6:2024. Dokumen daftar BSN memberi identitas standar, bukan persetujuan pemakaian pada kolam ini. Tidak ada ambang warning/critical milik Fiscycle yang ditandai approved. `policy_v21.json` menyimpan metadata literatur terpisah dari kebijakan operasional. [Daftar BSN](https://bsn.go.id/uploads/download/laporan_kinerja_direktorat_ps_akkpk_2024.pdf#page=95)

## 5. Model A · optimasi dan episode

Aturan memisahkan invalid, missing, perubahan naik/turun, indikasi flatline, deviasi temporal, deviasi multivariat, dan pelanggaran ambang yang dikonfigurasi. Flatline butuh durasi spesifik sensor (kuantil durasi train dengan lantai 60 menit) serta aktivitas parameter lain. Skor temporal memakai residual median trailing dan skala berbasis median residual historis. Dua Isolation Forest dipasang ulang dengan batas review train/selection dan hanya persetujuan dua view yang menjadi sinyal episode multivariat. Episode memerlukan 3 flag, 3 bacaan pulih, dedup per kategori selama 30 menit, dan eskalasi review setelah 30 menit. Gap memutus episode. Kebijakan ambang operasional yang disahkan, bila kelak ada, memiliki jalur terpisah.

| Periode | Flag/hari V2.0 | Flag/hari V2.1 | Episode review gabungan/hari | Kandidat notifikasi/hari |
|---|---:|---:|---:|---:|
| Selection | 134,00 | 14,00 | 1,25 | 2,00 |
| Kalibrasi | 145,25 | 25,25 | 0,75 | 1,00 |
| Benchmark lama | 294,33 | 105,83 | 3,50 | 5,83 |

Benchmark menghasilkan **635 flag**, **39 episode per kategori**, **21 episode setelah penggabungan overlap**, dan **35 kandidat notifikasi**. Median durasi gabungan 25,20 menit. Sebagai contoh, episode deviasi temporal pH 6 Desember mulai 16.37 WIB, terkonfirmasi 16.41 dan pulih 16.56. Pengelompokan menurunkan volume flag benchmark 64,04%. Ambang forest masih sensitif terhadap perubahan periode. Kedua forest sepakat pada 0 baris di selection dan kalibrasi, lalu 465 baris di benchmark. Dari 465 flag konsensus, 51 juga terdeteksi aturan temporal. Rinciannya di `anomaly_agreement.json`. Label kejadian independen masih kosong, sehingga penurunan volume tidak mengukur recall atau false positives. Cooldown berlaku per parameter dan kategori; dedup antar request membutuhkan ledger `event_id` pada backend dan histori yang mencakup onset.

## 6. Model B · metode dan ketidakpastian

Perbandingan menggunakan dua expanding fold di dalam train dan satu train→selection. Tiap fold membangun fitur per blok, hanya memakai data hingga origin, dan membuang target yang melewati ujung blok atau gap. Median, EWMA, seasonal persistence, drift, persistence, ridge direct/residual, ridge shrinkage, Elastic Net, HistGradientBoosting residual, diagnostik regime, recent weighting, late training, dan model per-sensor dibandingkan. Model dipilih dengan rata-rata gain ≥5% atas persistence, skill positif pada setidaknya dua fold, dan gain nonnegatif pada selection terakhir. Hasil parameter-specific tercatat dalam freeze. Kalibrasi membandingkan pita galat absolut tetap dan pita berbobot volatilitas yang dibatasi. Pilihan dibuat dari bagian akhir blok kalibrasi setelah purge berdasarkan waktu target.

Pada benchmark, cakupan interval nominal 90% menjadi **50,9–84,9%**, jadi seluruh interval tetap eksploratif. Suhu 30 menit membaik dari 67,7% menjadi 81,9%, sementara kekeruhan dan TDS 120 menit kehilangan cakupan. `forecast_benchmark.csv` merinci MAE/RMSE/R²/bias, cakupan, lebar pita, residual autocorrelation serta stable/changing. `forecast_error_review.csv` menambahkan median absolute error dan tingkat target identik dengan origin. Sebagai contoh, sekitar 39,8% target suhu +30 menit sama dengan nilai asal, yang menguatkan persistence sebagai baseline. MAE dan kuantisasi juga menunjukkan perbedaan antara skenario suhu dan derau/spike kekeruhan. Analisis ini tidak mengaitkan lonjakan atau penurunan dengan tindakan budidaya tertentu.

## 7. Model C · klasifikasi onset eksperimen

Positif mensyaratkan onset baru dan 3 bacaan kontinu di luar rentang, dengan konfirmasi dalam blok; aktif saat origin dikeluarkan, gap/coverage kurang menghasilkan unknown. Episode yang terpisah ≤30 menit di-cluster untuk hitungan evaluasi dan bobot training, sehingga jumlah berikut adalah cluster observasional, bukan kejadian biologis independen. Train vs selection memuat 13/4 cluster pH dan 24/3 cluster suhu. Dua metode langsung dilatih dengan bobot episode dan kelas. RF menang pada keenam target atas Logistic Regression di selection. Blok kalibrasi memuat 4 cluster pH dan 3 suhu, di bawah syarat eksperimen sigmoid yang dibekukan minimal 5. Isotonic dan output probabilitas terkalibrasi belum layak. API menyediakan skor mentah hanya ketika mode replay riset diaktifkan; realtime tetap abstain.

| Target | Menit | Ambang | Cluster benchmark | Metode | PR-AUC | Precision | Recall | Brier mentah | Lead median, menit | Status |
|---|---:|---|---:|---|---:|---:|---:|---:|---:|---|
| pH | 30 | BI 6,5–8 | 9 | RF | 0,126 | 0,104 | 0,556 | 0,190 | 29,40 | experimental |
| pH | 60 | BI 6,5–8 | 9 | RF | 0,234 | 0,219 | 0,401 | 0,264 | 58,80 | experimental |
| pH | 120 | BI 6,5–8 | 9 | RF | 0,199 | 0,144 | 0,655 | 0,276 | 115,50 | experimental |
| Suhu | 30 | KKP 25–30 °C | 6 | RF | 0,611 | 0,651 | 0,583 | 0,036 | 29,40 | experimental |
| Suhu | 60 | KKP 25–30 °C | 6 | RF | 0,648 | 0,696 | 0,522 | 0,061 | 58,80 | experimental |
| Suhu | 120 | KKP 25–30 °C | 6 | RF | 0,542 | 0,719 | 0,599 | 0,124 | 119,70 | experimental |
| Kekeruhan | 30 | Belum tersedia | — | — | — | — | — | — | — | unavailable |
| Kekeruhan | 60 | Belum tersedia | — | — | — | — | — | — | — | unavailable |
| Kekeruhan | 120 | Belum tersedia | — | — | — | — | — | — | — | unavailable |
| TDS | 30 | Belum tersedia | — | — | — | — | — | — | — | unavailable |
| TDS | 60 | Belum tersedia | — | — | — | — | — | — | — | unavailable |
| TDS | 120 | Belum tersedia | — | — | — | — | — | — | — | unavailable |
| Overall | 30 | Cakupan <4 parameter | — | — | — | — | — | — | — | unavailable |
| Overall | 60 | Cakupan <4 parameter | — | — | — | — | — | — | — | unavailable |
| Overall | 120 | Cakupan <4 parameter | — | — | — | — | — | — | — | unavailable |

Lead time memakai peringatan benar terawal per cluster terdeteksi. File `risk_benchmark.json` menyimpan F1, ROC-AUC, confusion matrix, reliability skor mentah, event recall, dan episode alert negatif per hari. C2 membandingkan titik keluaran B pada grid +30/+60/+120 yang tersedia hingga horizon; batas antara titik belum tercakup dan keluarannya warning biner. Proximity rule mengungguli classifier pH pada ketiga horizon (PR-AUC 0,480/0,483/0,560). Model B grid warning mengungguli classifier pada suhu 120 menit (0,623 vs 0,542). RF lebih kuat pada suhu 30/60 menit dalam benchmark ini. Tidak ada produksi hybrid C1+C2 atau agregasi overall. Membangun hybrid dengan prakiraan out-of-fold layak diuji setelah jumlah episode meningkat. Brier dan reliability dari skor mentah menjadi diagnostik, tanpa klaim kalibrasi.

## 8. Kontribusi TDS

Ridge residual diuji pada pasangan identik melalui lima pilihan fitur. Pada rata-rata MAE lintas fold dan horizon dalam tiap parameter, tanpa TDS memberi pH 0,2137, suhu 0,1128, kekeruhan 3,9053. Penambahan TDS saat ini memberi 0,2739 / 0,1532 / 3,9454. Versi riwayat+tren memberi 0,3036 / 0,1550 / 4,2430. Tabel lengkap membedakan current, lags, history serta interaction dan mencatat hasil per horizon. Pemenang pH 30 serta suhu 30/60 tidak menggunakan TDS. Suhu 120 memakai TDS karena agregat validation pada algoritma yang sama lebih baik dengan TDS. TDS tetap merupakan target forecast tersendiri.

## 9. Perbandingan B terhadap V2.0

Angka berikut dari **benchmark yang sudah pernah dilihat**. Pemeriksaan terpisah merekonsiliasi **45.892 pasangan**, waktu origin/target, aktual, dan prediksi V2.0 dengan file lama. HGB adalah HistGradientBoosting dengan target residual. Semua target tetap tersedia untuk demo.

| Parameter | Menit | Metode lama → baru | MAE lama | MAE baru | Skill lama → baru | Status baru |
|---|---:|---|---:|---:|---:|---|
| pH | 30 | Persistence → HGB | 0,104 | 0,109 | 0,00% → −5,09% | experimental |
| pH | 60 | Persistence → Persistence | 0,180 | 0,180 | 0,00% → 0,00% | baseline_only |
| pH | 120 | Persistence → Persistence | 0,300 | 0,300 | 0,00% → 0,00% | baseline_only |
| Suhu | 30 | Linear → HGB | 0,152 | 0,125 | −6,13% → +12,92% | experimental |
| Suhu | 60 | Linear → HGB | 0,257 | 0,206 | +4,63% → +23,54% | experimental |
| Suhu | 120 | Linear → HGB | 0,478 | 0,353 | +1,70% → +27,44% | experimental |
| Kekeruhan | 30 | Persistence → Median | 1,650 | 1,846 | 0,00% → −11,88% | baseline_only |
| Kekeruhan | 60 | Persistence → Median | 2,305 | 2,495 | 0,00% → −8,25% | baseline_only |
| Kekeruhan | 120 | Persistence → Median | 3,343 | 3,552 | 0,00% → −6,26% | baseline_only |
| TDS | 30 | Persistence → Persistence | 3,884 | 3,884 | 0,00% → 0,00% | baseline_only |
| TDS | 60 | Persistence → Persistence | 6,897 | 6,897 | 0,00% → 0,00% | baseline_only |
| TDS | 120 | Persistence → HGB | 12,209 | 11,948 | 0,00% → +2,13% | experimental |

Rata-rata skill antartarget naik dari 0,02% menjadi 2,88%. Empat target membaik, empat tetap, empat memburuk. Bundle tetap mengikuti pilihan sebelum benchmark, agar hasil dapat direproduksi tanpa seleksi dari data benchmark.

## 10. Matriks kesiapan

| Domain | Software | Riset | Operasional |
|---|---|---|---|
| A | API dan episode lulus tes | experimental | Alert butuh review lapangan, SOP dan dedup backend. |
| B | 12 target lulus tes | 5 experimental, 7 baseline_only | Kandidat prioritas suhu. Perlu uji prospektif dan interval terverifikasi. |
| C | API, baseline peringatan dan training jalan | 6 experimental, 9 unavailable | Enam target yang dilatih belum layak probabilitas; sembilan target tanpa label sah. |
| Generalisasi | Guard pond baru | Satu kolam | Belum tervalidasi lintas kolam/spesies. |

## 11. API dan implementasi

Enam endpoint lama tetap tersedia. V2.1 menambahkan `active_events`, `notification_events`, `threshold_approval`, `probability_reliability`, dan per-target readiness. Backend memasok histori UTC ber-offset dan menggunakan bearer token. Replay riset harus diaktifkan eksplisit. Failed artifact integrity menghasilkan health `LOAD_FAILED`; missing, stale, origin sebelum fit dan pond asing memberi hasil kosong sesuai alasan. Konkruensi dan penyimpanan ledger alert merupakan tanggung jawab integrasi. Lihat [OpenAPI V2.1](OPENAPI_V21.json).

## 12. Pengujian

**13 tes otomatis lulus**, dengan satu warning deprecation TestClient. HTTP loopback dengan bundle V2.0 dan V2.1 masing-masing mencocokkan seluruh 12 prediksi. Bundle baru juga diuji dengan replay opt-in yang memunculkan tiga skor di fixture asli, tanpa angka probabilitas. Mode realtime menahan skor riset, pond asing abstain, dan token hilang mendapat 401. Prosedur prospektif menolak CSV lama saat diuji. Bukti tersimpan di `artifacts/v2.1.0-optimized/package_verification.json` dan `api_smoke.json`. `pip check` lulus. File asli CSV, bundle, freeze, laporan benchmark dan smoke V2.0 tetap cocok dengan ZIP.

## 13. Deployment

Dockerfile kini memilih bundle V2.1 melalui build arg, memeriksa checksum dan memuat model saat build, menjalankan non-root, satu worker serta healthcheck, dan meminta token. Allowlist mengeluarkan data raw, matriks prediksi, env lokal, cache dan laporan. Estimator yang terpilih hanya memerlukan stack scikit-learn yang sudah dipatok. Docker Engine tidak tersedia sehingga build/run Linux belum dapat diverifikasi. Cloud dan integrasi aplikasi belum dijalankan.

## 14. Lokasi file

- `app/water_v2/optimization.py`, `events_v21.py`, `risk_v21.py`, `runtime_v21.py`, dan `policy_v21.json` memuat implementasi baru. `api.py` mendukung dua format bundle.
- `tools/optimize_water_v21.py` memisahkan develop, benchmark dan prospective. `tools/review_water_v21.py` memverifikasi kecocokan pasangan serta membuat grafik. `tools/water_v2_smoke.py` mendukung format freeze baru.
- `tests/test_water_v21.py` memeriksa kausalitas, episode, censoring aktif/dekat, blok realtime dan konsistensi probabilitas lintas horizon.
- `artifacts/v2.1.0-optimized/` memuat bundle/checksum, audit, skor, tabel perbandingan, kelayakan, grafik, dan hasil HTTP. `artifacts/` dan `reports/` memuat hasil awal.

## 15. Menjalankan

Di `new ai`, jalankan `START_WINDOWS.cmd` dan buka `http://127.0.0.1:8002/docs`. Perintah manual, reproduksi, contoh replay aktual, mode rollback, dan cara build Docker ada di [README](../README.md).

## 16. Batas dan evaluasi prospektif

Gunakan CSV baru dari kolam yang sama. Semua timestamp harus setelah observasi terakhir 11 Desember 2026 14.59 UTC pada data lama. Rekam versi perangkat, firmware, skala sensor, gangguan, dan pengukuran rujukan operator selama pengumpulan. Pastikan dataset benar-benar baru bagi pemilih model. Bekukan metode, kebijakan dan metrik sebelum membuka label. Jangan pakai data baru untuk sekaligus pilih model dan klaim uji independen.

```powershell
.\.venv\Scripts\python.exe tools/optimize_water_v21.py prospective --csv data/data_control_future.csv --output artifacts/v2.1.0-optimized
```

Perintah memeriksa freeze, menolak periode overlap dan pond lain, serta menulis folder hasil baru dengan suffix hash data. Forecast harus dinilai pada pasangan valid dan periode perubahan, dibandingkan dengan persistence dan V2.0. Untuk A, cocokkan episode dengan log independen, lalu hitung false alert harian dan sensitivitas episode. Untuk C, verifikasi skala, persetujuan rentang, dan event di setiap blok sebelum melatih kalibrator; siapkan evaluasi independen setelahnya. Generalisasi pond lain memerlukan evaluasi transfer yang terpisah.

## 17. Keputusan akhir

Gunakan V2.1 untuk demo event review, forecasting dan penelitian risiko lewat replay. Suhu adalah kandidat paling kuat untuk uji prospektif. Tahan promosi model kekeruhan/pH 30 menit, interval operasional, dan probabilitas risiko sampai validasi yang relevan tersedia.
