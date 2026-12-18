# Fiscycle Water AI Engine V2

Hasil 14 Desember 2026 · **GO untuk demo riset lokal, NO-GO untuk alarm operasional atau penggantian Water v1.** API memuat dua Isolation Forest dan tiga regresi linear suhu, serta baseline persistence untuk sembilan target. Model C mengembalikan status `unavailable` beserta alasan. Bundle dikunci sebelum uji holdout dan berhasil direproduksi melalui HTTP untuk 12 keluaran.

## Audit proyek dan posisi V2

- Riset Water sebelumnya berada di `.agents/skills/fiscycle-water-ai/`. Notebook A mengeksplorasi QA, Isolation Forest dan alternatif. Notebook B dan `train_validate.py` memakai pemisahan waktu dan persistence sebagai pembanding. Paket sebelumnya memprediksi pH, suhu dan kekeruhan pada 30/60/120 menit. API v1 menggunakan `app/services/water_core.py` dan `app/routers/water_quality.py`, menerima timestamp WIB tanpa offset, dan menyimpan riwayat analisis di SQLite. Isolation Forest di v1 bersifat eksperimen opsional. Replay privat bergantung pada file eksternal.
- Kode lama memilih lag terdekat yang masih sebelum origin dan memasangkan target dalam segmen yang sama. V2 menjadikan lag backward as-of terhadap waktu lag, memakai QA per parameter, dan memisahkan train, pemilihan, kalibrasi serta holdout sebelum konstruksi label. V2 tidak mengambil artefak yang dikunci untuk kolam dan skema lain. Tidak ada penggabungan data Udanor, cuaca, atau data BSF.
- Dataset E01–E05 yang memiliki 23.902 observasi berasal dari proyek `fp-ml` dan periode berbeda. Snapshot yang dilaporkan tidak cocok untuk uji final E04/E05 karena 23 bacaan suhu train diperlakukan berbeda. Split, artefak serta lock E01–E05 tetap terpisah dari evaluasi V2 ini.
- V2 menggunakan FastAPI dengan dependensi terkunci di paket `new ai` dan entry point `app.water_v2.api:app`. Pemisahan entry point menjaga kontrak payload dan startup lama dari perubahan skema, model dan status kesiapan. Kontrak V2 adalah API batch history tanpa konektor database/IoT. Klien menyediakan riwayat asli. Health/status dan inferensi V2 diuji lokal. Integrasi UI, hardening cloud, dan penggunaan langsung di kolam belum diverifikasi.

## Data dan keputusan QA

`data_control.csv` berisi **25.933 baris, 17 kolom**, kolam `catfish_control`. SHA-256 `c923ea754f0fa16a44029268e0ea7acf270d3fb6d968b943c296793f47a0f0e9`. Rentang 3 November 20.36.37 hingga 11 Desember 21.59.35 WIB. Tidak ditemukan ID, baris, atau timestamp duplikat, timestamp mundur, maupun perbedaan `created_at_wib` terhadap konversi UTC. Median interval 125,996 detik. Ada 22 gap >5 menit, 13 >10 menit, dan 2 >1 jam. Terpanjang 92 menit 6 detik.

Ada 491 pH kosong, seluruhnya di train. Suhu, TDS, dan kekeruhan tidak memiliki nilai kosong. Diagnostik voltase utama dan noise masing-masing kosong di 3.987 baris. `rssi` kosong di 4.018, `ph_ema` di 5.162, dan `psu_status` di 8.640 baris. `ph_ema` dikeluarkan dari eksperimen karena cara pembentukan seri belum dikonfirmasi. `temperature` diperlakukan sebagai °C sesuai konteks perangkat, dengan verifikasi kalibrasi yang masih diperlukan. Skala TDS dan kekeruhan dipertahankan dalam unit mentah. TDS tidak menjadi proksi untuk amonia, toksisitas, oksigen terlarut, atau kesehatan ikan.

Analisis distribusi dibatasi pada train. Suhu berkisar 27,4–31,6, pH 0,10–13,17, kekeruhan 0–96,16, TDS 20–549. Kekeruhan 0 tercatat pada 4.431 baris. Nilai tersebut dipertahankan untuk pemeriksaan, termasuk indikasi rentetan konstan. Aturan teknik memisahkan nilai kosong dari pH di luar 0–14, sentinels suhu −127/0, TDS atau kekeruhan negatif, dan nilai nonnumerik. Aturan suhu 0 bersifat kebijakan perangkat konservatif dan tidak mengecualikan bacaan V2 di train. Nilai yang tidak biasa tetap tersedia sebagai kandidat review. Keluaran audit mencakup Pearson/Spearman, median per jam dan per hari, ringkasan QA, distribusi jeda, dan grafik.

Pada 19 November, median noise per jam turun dari 1.246 mV pukul 11.00 menjadi 216 mV pukul 12.00 dan 68 mV pukul 13.00 WIB. Pada train sebelum/sesudah pukul 13.00, median noise 1.161 vs 34 mV pada bacaan tersedia, sedangkan median pH 10,59 vs 7,60. Rentang sebelumnya memuat semua 491 pH kosong. Perubahan noise, tegangan, dan kelengkapan menjadi bukti pergeseran karakter pengukuran. Penyebabnya masih perlu dicocokkan dengan log perangkat dan pengukuran rujukan.

## Protokol waktu

| Blok | Observasi | Rentang WIB dibulatkan ke menit |
|---|---:|---|
| Train | 18.153 | 03 Nov 20.36 – 30 Nov 12.43 |
| Pemilihan | 1.945 | 30 Nov 12.45 – 03 Des 09.48 |
| Kalibrasi interval | 1.945 | 03 Des 09.50 – 06 Des 05.52 |
| Holdout | 3.890 | 06 Des 05.54 – 11 Des 21.59 |

Timestamp internal dalam UTC. Lag backward as-of 5/10/15/30/60/120 menit memakai toleransi 180 detik. Rolling mean, median, simpangan baku, min, max, dan range memakai jendela trailing 15/30/60 menit. Fitur juga mencakup rate, selisih, tren 60 menit, siklus jam WIB, interaksi pH×TDS dan kekeruhan×TDS, serta indikator missing, usia pengukuran valid dan panjang rentetan. Histori tidak diinterpolasi atau diisi mundur. Transformasi median/scaler linear hanya fit pada train. Model pohon menangani missing secara native. Fitur utama memakai empat parameter. Diagnostik hanya diuji sebagai ablation karena ketersediaannya dalam produk belum disahkan.

Forecast memakai origin setelah warmup 60 menit. Pasangan target berada dalam ±90 detik dari waktu nominal, dengan kecocokan terdekat dan pemecah seri ke timestamp yang lebih akhir. Target, origin, serta semua observasi parameter itu di antaranya harus valid dan berada dalam satu segmen. Satu gap >600 detik memutus segmen. Window `H+90 detik` wajib selesai dalam blok origin, sehingga akhir train/validation dipurge tanpa menambahkan observasi dari blok lain. Fitur dihitung ulang per blok. Hash CSV, kebijakan, kode, dependensi dan bundle dikunci sebelum skor holdout dihitung. Statistik dari data test dipakai untuk pelaporan, bukan memilih ulang pemenang.

## Model A · hasil dan batas

Rule engine mengeluarkan status validitas dan kode alasan per parameter. Kenaikan/penurunan dihitung per menit dan dibandingkan dengan kuantil train 0,5/99,5%. Rentetan nilai sama ≥60 menit ditandai kemungkinan stuck. Ambang operasional, termasuk pelanggaran persisten, hanya dihitung bila konfigurasi berisi sumber dan penanggung jawab yang disahkan. Isolation Forest memakai fitur titik empat sensor dan versi kontekstual dengan rate/lag/rolling. Ambang masing-masing dipilih di blok pemilihan pada kuantil skor 98%. Skor berorientasi makin tinggi makin tidak lazim.

| Blok | Baris | Rule | Salah satu Isolation Forest | Keduanya | Gabungan per tanggal WIB teramati |
|---|---:|---:|---:|---:|---:|
| Validation kalibrasi | 1.945 | 547 | 135 | 101 | 145,25 |
| Holdout | 3.890 | 1.046 | 1.116 | 396 | 294,33 |

Di holdout, forest titik memicu 904 dari 3.890 bacaan eligible. Forest kontekstual memicu 1.089 dari 3.861. Aturan sering menandai suhu identik (641 baris). Contoh untuk review mencakup penurunan TDS pada 6 Desember 09.48 WIB (rule dan model kontekstual) serta konteks tidak lazim pada 09.58 WIB (model saja). Kenaikan volume flag sesudah pemilihan menunjukkan sensitivitas terhadap pergeseran distribusi. Hitungan berbasis baris, sehingga beberapa alert bisa berasal dari satu episode. Ground truth independen tidak tersedia. Precision, recall, dan false-alarm rate belum dapat ditetapkan. Kesiapan `experimental` untuk ML, `baseline_only` bagi jalur aturan.

## Model B · hasil holdout konfigurasi beku

Semua 12 tugas dibandingkan pada validation pemilihan dengan persistence, Linear Regression, Random Forest, XGBoost, dan LightGBM. Regresi linear menang untuk tiga horizon suhu dengan kenaikan skill validation 22,10%, 39,57%, dan 47,20%. Sembilan tugas lain mempertahankan persistence karena tidak memenuhi batas kenaikan 5%. Paket holdout mengevaluasi pilihan beku dan persistence pada pasangan identik. CSV validation menyimpan 60 baris kandidat, jumlah, MAE, RMSE, R², bias, dan skill. Kandidat yang kalah tidak dijalankan untuk memilih ulang pada holdout.

| Parameter | Menit | Algoritma | Pasangan | MAE | RMSE | R² | MAE persistence | Skill | Interval teramati |
|---|---:|---|---:|---:|---:|---:|---:|---:|---:|
| pH | 30 | Persistence | 3.844 | 0,1039 | 0,2034 | 0,9497 | 0,1039 | 0,00% | 85,72% |
| pH | 60 | Persistence | 3.830 | 0,1803 | 0,3281 | 0,8684 | 0,1803 | 0,00% | 85,12% |
| pH | 120 | Persistence | 3.799 | 0,2998 | 0,5183 | 0,6665 | 0,2998 | 0,00% | 85,26% |
| Suhu | 30 | Linear | 3.844 | 0,1520 | 0,3261 | 0,9352 | 0,1432 | −6,13% | 67,69% |
| Suhu | 60 | Linear | 3.830 | 0,2575 | 0,5213 | 0,8347 | 0,2700 | +4,63% | 65,07% |
| Suhu | 120 | Linear | 3.799 | 0,4783 | 0,9313 | 0,4753 | 0,4866 | +1,70% | 68,23% |
| Kekeruhan | 30 | Persistence | 3.844 | 1,6502 | 5,4984 | 0,8944 | 1,6502 | 0,00% | 81,84% |
| Kekeruhan | 60 | Persistence | 3.830 | 2,3052 | 7,1260 | 0,8232 | 2,3052 | 0,00% | 78,77% |
| Kekeruhan | 120 | Persistence | 3.799 | 3,3431 | 10,0441 | 0,6503 | 3,3431 | 0,00% | 72,52% |
| TDS | 30 | Persistence | 3.844 | 3,8840 | 27,8949 | 0,8809 | 3,8840 | 0,00% | 62,23% |
| TDS | 60 | Persistence | 3.830 | 6,8969 | 34,9603 | 0,8135 | 6,8969 | 0,00% | 57,02% |
| TDS | 120 | Persistence | 3.799 | 12,2087 | 45,4956 | 0,6856 | 12,2087 | 0,00% | 55,20% |

Skill = `100 × (1 − MAE / MAE persistence)`. Coverage origin 97,66–98,82%. Baris stable/changing pada CSV memakai kuartil atas besar perubahan yang dihitung di train. Contohnya, MAE pH 30 menit 0,0331 pada periode stabil dan 0,3604 ketika berubah lebih besar. Interval simetris memakai kuantil galat absolut pada blok kalibrasi kronologis dengan nominal 90%. Seluruh 12 target berada di bawah nominal pada holdout. API melabeli cakupan interval sebagai **nominal**. Jangan gunakan sebagai jaminan operasional. Observasi dari satu kolam dan window overlap tidak bisa dianggap sampel biologis independen.

| Ablation validation | Kandidat dan perbandingan | Hasil |
|---|---|---|
| Tanpa TDS | Algoritma learned terbaik per tugas dipasang ulang dengan pasangan penilaian sama. Seluruh fitur/interaksi TDS dikeluarkan. Sembilan target pH/suhu/kekeruhan. | MAE turun pada 6/9 ketika TDS dikeluarkan, rata-rata −4,92%. TDS membantu 3/9, termasuk pH 30 menit dan kekeruhan 120 menit. Manfaat tidak konsisten. |
| Tambah diagnostik | Algoritma dan pasangan penilaian sama, tambah nilai diagnostik pada origin. | Membantu 4/12, rerata MAE +10,42%. |
| Fit hanya periode setelah transisi | Histori training dibangun ulang mulai 19 Nov 13.00 WIB, dengan warmup sendiri dan pasangan penilaian sama. | Membantu 4/12, rerata MAE +57,03%. Lama training berbeda, sehingga efek kualitas sensor tidak dapat dipisahkan dari berkurangnya data. |

Semua ablation hanya memakai validation dan memakai algoritma pembanding yang sama per tugas. Rata-rata berupa mean perubahan relatif antar tugas, sehingga kerugian besar dapat mendominasi. Desain ini mengukur pengaruh fitur pada benchmark terkendali, bukan sebab perubahan fisik.

## Model C dan kesiapan

Konfigurasi aktif berisi 0 ambang operasional dengan sumber dan persetujuan yang tersedia. **15/15 target `unavailable`.** Jumlah positif/negatif serta episode tidak dapat dihitung dan disimpan sebagai `null`. Seluruh origin diberi label unknown. Tidak ada pelatihan classifier, baseline rate, atau metrik/kalibrasi probabilitas untuk label yang tidak tersedia.

`risk.py` memisahkan episode aktif, onset baru, dan censoring. Jika ambang sudah disahkan, satu episode membutuhkan tiga bacaan berturut-turut pada segmen yang sama. Onset harus berada dalam `(t, t+H]`. Konfirmasi boleh menyusul sampai dalam batas blok yang sama tanpa putus kontinuitas. Label negatif mensyaratkan cakupan valid sampai horizon. Episode aktif pada origin dikeluarkan, episode left-censored tidak dianggap onset, dan onset yang belum pasti karena akhir data menjadi unknown. Overall memakai gabungan kejadian parameter yang memenuhi syarat dan mensyaratkan keempat kebijakan tersedia. Konfirmasi minimum lintas blok berfungsi sebagai purge alami pada akhir seri. Feasibility menyimpan hitungan positif, negatif, episode berdurasi teramati, dan persentase unknown per blok bila label telah disahkan.

| Komponen | Readiness | Keputusan |
|---|---|---|
| QA aturan | `baseline_only` | Demo sensor dan pemeriksaan alasan. |
| A, dua Isolation Forest | `experimental` | Review manual diperlukan sebelum mengubah flag menjadi alarm. |
| B, pH/kekeruhan/TDS × 3 horizon | `baseline_only` | Nilai terakhir dan interval eksploratif. |
| B, suhu × 3 horizon | `experimental` | Pemenang validation dipertahankan; tidak ada yang menunjukkan ≥5% skill di holdout. |
| C, seluruh target | `unavailable` | Ambang sah dan jumlah episode independen dibutuhkan. |

`validated` dicadangkan untuk target yang memiliki bukti kualitas, pembanding yang relevan, dan pengujian independen yang memenuhi kriteria penggunaan. `insufficient_data` dipakai untuk histori inferensi yang tidak cukup atau label yang tersedia tetapi belum mendukung validasi. Untuk Model C berikutnya, audit coverage dan episode independen dulu, lalu bandingkan historical rate, forecast threshold, Logistic Regression, RF dan XGBoost. Kalibrasi dan pemilihan titik operasional dilakukan pada blok berbeda dari holdout. Prioritas berikutnya adalah validasi skala sensor dengan tim IoT, review kasus nyata untuk A, dan pengumpulan beberapa kolam serta periode peralatan untuk pengujian prospektif B/C.

## Jalankan ulang dan gunakan API

Ikuti [README paket](../README.md) untuk instalasi, training, pengujian, dan startup dari `new ai`. Bundle yang sudah dilatih berada di `artifacts/`.

Halaman interaktif tersedia di `http://127.0.0.1:8002/docs`. Gunakan mode `historical_replay` dengan `as_of` ber-offset serta `readings` berupa data yang sudah terlihat sampai waktu tersebut. Mode `realtime` memakai waktu server dan menerima histori yang tersedia melalui request. Kirim timestamp ISO dengan `Z` atau offset. API menolak duplikat dan bacaan sesudah origin, memisahkan gap, dan mengembalikan forecast `null` saat stale, origin terlalu awal untuk bundle, kolam berbeda, atau histori kurang. Target forecast diukur mulai dari timestamp bacaan terakhir. Untuk demo forecast, gunakan data aktual asal kolam yang sama pada periode sesudah freeze, dengan histori sekitar 2 jam atau lebih.

| Endpoint | Fungsi |
|---|---|
| `GET /health` | Kesiapan bundle dan status layanan. |
| `GET /models/status` | Kesiapan dan metode setiap domain/target. |
| `POST /predict/anomaly` | Flag per parameter, rule, skor dan status pelanggaran. |
| `POST /predict/forecast` | Dua belas target, nilai saat ini, perubahan, dan interval bila tersedia. |
| `POST /predict/risk` | Lima belas target dan alasan abstain. |
| `POST /predict/all` | Ketiganya dalam satu request. |

Kontrak JSON inti berupa `pool_id`, `mode`, `as_of` untuk replay, dan `readings[]` berisi `created_at`, `ph`, `temperature`, `tds`, `turbidity`. Gunakan `null` untuk pengukuran yang hilang. `water_v2_smoke.py` merupakan contoh klien HTTP yang menyusun request langsung dari file asli hingga origin, lalu membandingkan semua keluaran dengan CSV holdout. Jalankan di terminal kedua.

```powershell
.\.venv\Scripts\python.exe tools/water_v2_smoke.py --csv data/data_control.csv --run artifacts --reports reports --base-url http://127.0.0.1:8002
```

Untuk melakukan deployment berikutnya, jalankan entry point yang sama sebagai service terpisah dari v1, pasang folder bundle lokal terpercaya secara read-only, isi `FISCYCLE_AI_SERVICE_TOKEN` dari secret platform dan gunakan TLS di gateway. Klien backend mengirim `Authorization: Bearer <token>`. Batasi akses, timeout, serta ukuran request di gateway. Bundle joblib adalah serialisasi yang mengeksekusi kode saat dimuat. Hash menguji integritas artefak lokal, jadi distribusikan bundle dan manifest melalui jalur yang dipercaya. Startup Docker V2, endpoint cloud dan API tim belum diuji.

## Berkas dan bukti

- `app/water_v2/` memuat `data.py`, `anomaly.py`, `risk.py`, `api.py` dan `policy.json`. Isi `operational_thresholds` hanya dengan `minimum` dan/atau `maximum`, `approved_source`, dan `approved_by` setelah disahkan.
- `tools/water_v2_experiment.py` menjalankan audit, fit, freeze dan evaluasi. `tools/water_v2_plot.py` mereproduksi visualisasi. `tools/water_v2_smoke.py` menjalankan pemeriksaan HTTP nyata.
- `tests/test_water_v2.py` berisi enam tes QA/kausalitas, label dan API. Semuanya lulus, dengan satu warning deprecation TestClient. Smoke test loopback lulus lima kelompok pemeriksaan, termasuk autentikasi, status `STALE` untuk jeda sehari, dan 12 keluaran yang cocok dengan artefak offline. Pemeriksaan terpisah mencocokkan 45.892 pasangan prediksi holdout dengan nilai CSV, batas waktu, segmen, dan metrik agregat.
- `artifacts/` menyimpan `bundle.joblib` dan `freeze.json`. `reports/` memuat tabel validation/test, hasil ablation, audit, grafik, kelayakan Model C, dan bukti smoke test. CSV sumber, prediksi rinci, dan bundle terlatih disimpan lokal dan diabaikan Git.
