# Audit teknis Fiscycle Water AI

**19 Desember 2026 WIB**

Dashboard publik merespons. Status bridge lama menunjukkan `DETERMINISTIC_FALLBACK`. Kesiapan Water V3 di produksi belum dapat ditetapkan dari respons tersebut karena route Water V3 memakai upstream terpisah. Paket AI yang tersedia di workspace lulus uji A/B/C lewat HTTP lokal. Jalur IoT produksi hingga dashboard belum terverifikasi dengan rekaman insiden yang sama.

Dua temuan utama pada source branch `prod`. Pertama, route dashboard menerima respons gabungan dari FastAPI tetapi membuang seluruh forecast sebelum merespons frontend. Kedua, fallback Next.js memakai ambang database **8 NTU** dengan margin **25 NTU** dan menghasilkan **76/100** pada kekeruhan stabil **3 NTU**. Ambang FastAPI di paket handover adalah **88,8 NTU**. Reproduksi terkendali pada kode `prod` juga menghasilkan pH **47,10**, suhu **0**, overall **76**, dan empat status anomali `normal`. Histori asli dan mode eksekusi insiden belum diperoleh.

## 1. Identitas deployment dan batas bukti

| Lapisan | Bukti yang diperiksa | Hasil |
|---|---|---|
| Domain produksi | HTTPS `GET /` dan `GET /api/ai/bridge` | Keduanya HTTP 200 dengan verifikasi TLS menggunakan curl bawaan Windows. Bridge mengembalikan `mode=DETERMINISTIC_FALLBACK`, `service=fiscycle-model-api-v2.1.0`, dan `services.water_quality.ready=true` dari respons fallback. |
| Source dashboard | Branch GitHub `prod` di `7579788bf420c4bc2dced4230f518e939e4721d8` | Ref GitHub, blob route, parser, komponen, dan status Vercel sukses diverifikasi. Daftar deployment GitHub kosong, sehingga commit yang dilayani domain saat permintaan belum dapat dikaitkan langsung dengan ID deployment. Checkout frontend lokal `d60c8d2` lebih lama dan dikeluarkan dari diagnosis utama. |
| Penyedia dan route Water V3 | README `prod` menyebut FastAPI Azure. Route rekomendasi membaca `FISCYCLE_WATER_V3_URL`, `FISCYCLE_WATER_V3_TOKEN` dan `FISCYCLE_WATER_V3_POOL_ID`. | URL origin runtime dan image digest belum tersedia. Status publik legacy memeriksa `FISCYCLE_AI_URL`, jalur yang berbeda. Path `/health` dan `/models/status` pada domain frontend mengembalikan 404. |
| Sensor dan data insiden | `GET /api/pools/telemetry`; pencarian data lokal | Route produksi merespons 401 `Belum login`. Pemeriksaan 25.933 baris `data_control.csv` dan 180 baris fixture replay tidak menemukan keempat bacaan sekaligus pada presisi tampilan. Data tersebut mencakup periode historis yang lebih awal. |
| Runtime AI lokal | ZIP paket di workspace dan salinan Downloads memiliki SHA-256 identik, lalu source dan bundle dibandingkan byte demi byte dengan ZIP | `release=3.0.0-final`, bundle `water-v3.0.0-shadow`, policy efektif `clarias-and-site-excursion-research-v3+7d70d59ff408`. `/health` 200, `artifact_status=VERIFIED`, `worker=running`. `/models/status` 200 dengan bearer audit lokal. |

[Respons bridge produksi dan status Vercel](reports/deployment-audit/PRODUCTION_PUBLIC_RESPONSES.json) · [Probe endpoint produksi](reports/deployment-audit/PRODUCTION_ENDPOINT_PROBES.json) · [Health dan katalog model lokal](reports/deployment-audit/API_HEALTH_MODELS_LOCAL.json) · [Commit branch prod](https://github.com/fardanhafidz/fiscycle/commit/7579788bf420c4bc2dced4230f518e939e4721d8) · [Konfigurasi branch deploy](https://github.com/fardanhafidz/fiscycle/blob/7579788bf420c4bc2dced4230f518e939e4721d8/vercel.json)

Artefak lokal terverifikasi.

| Berkas | SHA-256 |
|---|---|
| `FISCYCLE_AI_FINAL.zip` | `8af14a2e2b1f61a999fb45a15d59a5310725c3a030384a048622c1db10aa87c9` |
| `bundle.joblib` | `0c398479e0591315f6b977cf0ee2d6d41d6575897c18c8d5ad4faf2298e7573c` |
| `app/water_v3/api.py` | `1a77f0ad9fd3b3b7deb3121a6abfafaa2c09653edf2764f6b28e27894f08bccc` |
| `app/water_v3/release.py` | `cfc9f1562ce2d030c5c861389cb11b64a488784a988a63cff8d97bb4fe85687b` |
| `app/water_v3/model.py` | `9c496c2e6f3ad9de018467ac690f890e864b934e2db3515b5926c4f94af56da8` |
| `app/water_v3/final_policy.json` | `a14604f4db9d428c60fbdf059c495ff1b49f6afb04723c431251b45ccfab94fd` |

FastAPI membaca `FISCYCLE_FINAL_POLICY` sebagai path berkas saat startup. Jika kosong, ia memuat JSON bawaan dan menghitung fingerprint dari isi konfigurasi yang sudah divalidasi. Nilai environment variable dan fingerprint yang aktif pada origin produksi tetap belum terverifikasi. Fallback TypeScript memakai `resolveWaterThresholds(poolRow)` dan policy ID statis `fiscycle-local-v3-policy`. Perubahan efektif per kolam tidak tercermin pada ID fallback. [Startup lokal](app/water_v3/api.py#L153) · [Policy bawaan](app/water_v3/final_policy.json) · [Policy fallback](https://github.com/fardanhafidz/fiscycle/blob/7579788bf420c4bc2dced4230f518e939e4721d8/lib/ai/waterV3.ts#L205-L244)

Review otomatis menolak akses baca langsung ke database sensor karena perintah akan mengambil kunci API dari seed dan membaca telemetri yang berpotensi privat. Penelusuran dilanjutkan melalui endpoint publik, source `prod`, dan data lokal. Penyelesaian jejak insiden memerlukan ekspor baca-saja oleh pihak yang berwenang. Pembacaan TLS Python sempat gagal pada sertifikat menurut trust store Python. Uji ulang dengan curl Windows berhasil dengan TLS terverifikasi. Hasil publik di laporan memakai pengujian yang berhasil tersebut.

## 2. Model A — Deteksi anomali

FastAPI memeriksa empat parameter melalui validitas fisik dan sentinel, gap dan freshness, perubahan mendadak, flatline kontekstual, dan deviasi robust. Isolation Forest melengkapi detektor bila bundle dan konteks sesuai. Histori difilter per kolam dan segmen. Gap lebih dari 600 detik memutus segmen. Freshness menggunakan timestamp sensor dan jam evaluasi. Output per sensor mencantumkan status, unit, kualitas data, dan reason codes. Mode callback menyimpan episode, deduplikasi, konfirmasi dan recovery di SQLite. Panggilan stateless dashboard memakai histori yang diberikan upstream dan tidak menyimpan episode tersebut.

Fallback Next.js memakai aturan kontekstual sendiri, tanpa Isolation Forest. Ia juga menilai pelampauan ambang database untuk peringatan dan konfirmasi anomali. Makna badge **Normal** pada kartu adalah tidak ada flag pada bacaan dan histori yang dinilai. Hasil ini tidak menjamin kondisi air aman. Pada uji lokal, keempat status bisa normal meski Model C memberi risiko tinggi akibat kedekatan, arah tren, atau pelampauan ambang riset. Pada histori satu bacaan, Model A masih dapat menunjukkan `normal` setelah pemeriksaan yang mungkin dilakukan pada titik itu.

[Implementasi QA dan fitur](app/water_v3/model.py#L45) · [Detektor fallback](https://github.com/fardanhafidz/fiscycle/blob/7579788bf420c4bc2dced4230f518e939e4721d8/lib/ai/waterV3.ts#L615-L817) · [HTTP uji Model A/B/C](reports/deployment-audit/LOCAL_SCENARIOS_ACTUAL_HTTP.json)

## 3. Model B — Forecast

| Parameter | +30 menit | +60 menit | +120 menit |
|---|---|---|---|
| pH | HistGradientBoosting residual | Persistence terpilih | Persistence terpilih |
| Suhu | HistGradientBoosting residual | HistGradientBoosting residual | HistGradientBoosting residual |
| Kekeruhan | Median terpilih | Median terpilih | Median terpilih |
| TDS | Persistence terpilih | Persistence terpilih | HistGradientBoosting residual |

Semua 12 target berisi nilai numerik pada uji dengan histori memadai. API memberi `forecast_kind`, `method`, `reason_code`, `fallback`, waktu issue/target, nilai saat ini, dan unit pH, °C, NTU, ppm. Persistence fallback berbeda dari persistence terpilih. Fallback dapat berlaku karena histori pendek, kolam di luar domain fit, artefak opsional gagal, atau pemeriksaan keluaran gagal. Bacaan hilang, invalid atau stale dapat menghasilkan target kosong.

Katalog target dan hasil inferensi teruji di AI lokal. Pada source `prod`, `POST /predict/all?view=grouped` mengembalikan forecast. Parser membentuk hasil **A dan C saja**, BFF mengirim `anomaly` dan `risk`, dan halaman mobile menyimpan state dua bagian tersebut. Uji parser terhadap JSON FastAPI aktual mengonfirmasi bahwa 12 forecast di input hilang dari output parser. Proyeksi internal fallback untuk Model C berasal dari tren yang diredam, tanpa prediksi Model B dan tanpa keluaran forecast ke UI.

[Route BFF](https://github.com/fardanhafidz/fiscycle/blob/7579788bf420c4bc2dced4230f518e939e4721d8/app/api/ai/recommend/%5BpondId%5D/route.ts#L145-L187) · [Parser](https://github.com/fardanhafidz/fiscycle/blob/7579788bf420c4bc2dced4230f518e939e4721d8/lib/ai/waterV3.ts#L929-L1129) · [Halaman detail kolam](https://github.com/fardanhafidz/fiscycle/blob/7579788bf420c4bc2dced4230f518e939e4721d8/app/%28mobile%29/mitra/ponds/%5Bid%5D/page.tsx#L49-L93)

## 4. Model C — Reproduksi dan analisis akar masalah

Backend FastAPI menghitung 15 indikator. Untuk respons backend dengan token ingest, skor utama heuristik. Role riset dapat menerima keluaran classifier mentah ketika cocok dengan label dari bundle beku. `risk_probability=null`. Overall dihitung dari skor heuristik maksimum pada horizon yang sama, dengan cakupan dan kontributor. Jika ada skor classifier yang ditampilkan di role riset, overall tetap memakai heuristik per parameter.

| Parameter | FastAPI bawaan | Seed registry `prod` | Margin pada kedua jalur |
|---|---|---|---:|
| pH | 6,5–8,0 | 6,5–8,5 | 0,45 |
| Suhu | 25–30 °C | 26–32 °C | 2 °C |
| Kekeruhan | Maks 88,8 NTU | Maks 8,0 NTU | 25 NTU |
| TDS | Maks 506 ppm | Maks 500 ppm | 75 ppm |

Angka seed dan default skema adalah bukti source, bukan pembacaan row aktual produksi. Seed memasang batas di atas untuk beberapa kolam dan `resolveWaterThresholds` mengambil nilai row yang valid sambil mengambil margin default. Parser FastAPI juga mengganti metadata `entry.threshold` yang disajikan ke komponen dengan threshold database. Pada uji dengan JSON aktual FastAPI, skor kekeruhan tetap sama sementara label ambang berubah dari **88,8** menjadi **8**. Komponen normal menampilkan skor yang diterima dan membulatkannya ke bilangan bulat. Mode demo tertentu menjalankan fallback lagi di browser memakai fixture demo dan default-nya.

[Seed ambang](https://github.com/fardanhafidz/fiscycle/blob/7579788bf420c4bc2dced4230f518e939e4721d8/db/seed.sql#L71-L93) · [Default skema](https://github.com/fardanhafidz/fiscycle/blob/7579788bf420c4bc2dced4230f518e939e4721d8/db/schema.sql#L60-L65) · [Mapping threshold pada parser](https://github.com/fardanhafidz/fiscycle/blob/7579788bf420c4bc2dced4230f518e939e4721d8/lib/ai/waterV3.ts#L1012-L1069) · [Render skor dan threshold](https://github.com/fardanhafidz/fiscycle/blob/7579788bf420c4bc2dced4230f518e939e4721d8/components/ai/WaterAiDiagnosticsCard.tsx#L474-L504)

### Perhitungan 76/100

Fungsi produksi untuk fallback dieksekusi dari blob `cbfe29a854a185fbad16a3946ba618f0976a332d`. Fixture berisi enam timestamp, berjarak lima menit, dengan bacaan terakhir sesuai kasus. Kekeruhan stabil pada 3 NTU. Kasus kedua memakai pH yang bergerak perlahan dari 6,735 ke 6,730. Histori ini sengaja dibuat untuk eksperimen, dengan provenance tersimpan di hasil.

1. Jarak ke batas atas kekeruhan adalah `8 − 3 = 5 NTU`. Kedekatan adalah `clip(1 − 5/25, 0, 1) = 0,80`.
2. Untuk nilai yang stabil, kedekatan saat ini, proyeksi, dan tren masing-masing **0,80**. Volatilitas P90–P10 **0**. Bobotnya **0,20 / 0,55 / 0,20 / 0,05**. Tiga komponen pertama menyumbang **16 + 44 + 16**, sehingga skor **76**.
3. `score_type=heuristic`, `method=forecast_trend_proximity`, `active_violation=false`, dan `observed_outside=false`. Reason codes kekeruhan adalah `RESEARCH_EXCURSION_INDICATOR` dan `FORECAST_APPROACHES_RESEARCH_THRESHOLD`. Lantai crossing 70 dan lantai pelampauan sekarang 85 tidak terpakai.
4. Dengan ambang suhu seed 26–32 °C dan margin 2 °C, jarak terdekat dari 29,7 °C adalah 2,3 °C, sehingga skor **0**. Dengan batas atas bawaan FastAPI 30 °C, percobaan stabil yang sama menghasilkan **80,75**. Mengganti kekeruhan saja ke 8 NTU tidak cukup untuk mereproduksi overall 76.
5. pH yang konstan menghasilkan **46,44**. Tren pH terkendali sekitar **−0,0002 unit per menit** menaikkan skor +30 menit ke **47,10**, dibulatkan dashboard menjadi **47**. TDS 324 ppm menghasilkan **0** pada ambang seed 500 ppm. Overall pada ketiga horizon **76** dengan kontributor kekeruhan dan cakupan 4/4. Empat status anomali `normal`.

| Percobaan +30 menit | pH | Suhu | Kekeruhan | TDS | Overall |
|---|---:|---:|---:|---:|---|
| FastAPI default via HTTP lokal, fixture stabil | 46,44 | 80,75 | 0 | 0 | 80,75 · suhu |
| TypeScript dengan hanya batas kekeruhan 8 NTU | 46,44 | 80,75 | 76 | 0 | 80,75 · suhu |
| TypeScript, seluruh ambang seed, fixture stabil | 46,44 | 0 | 76 | 0 | 76 · kekeruhan |
| TypeScript, seluruh ambang seed dengan tren pH terkendali | 47,10 | 0 | 76 | 0 | 76 · kekeruhan |

**Akar mekanisme terkonfirmasi pada kode dan fixture.** Fallback menggabungkan ambang seed dengan margin tetap sehingga nilai stabil 3 NTU sudah berada cukup dekat dengan batas untuk melampaui kategori tinggi, walau tidak ada pelampauan aktual. Ketidaksesuaian label ketika upstream berhasil adalah bug tersendiri yang juga direproduksi. **Atribusi insiden tetap terbuka.** Bukti yang belum ada adalah input sensor pada saat kejadian, kolam dan horizon yang dipilih, jalur `aiEngine` yang dipakai, serta konfigurasi FastAPI yang efektif. Alasan fallback pada saat kasus belum diketahui. Seluruh hasil uji di sini berasal dari paket lokal atau fungsi dari source `prod`, dengan kasus hipotetis dipisahkan dari respons produksi aktual. [Reproduksi lengkap](reports/deployment-audit/RISK_REPRODUCTION.json) · [Respons FastAPI lokal](reports/deployment-audit/LOCAL_SCENARIOS_ACTUAL_HTTP.json)

## 5. Audit jalur integrasi

| Lokasi | Temuan |
|---|---|
| IoT → sumber data | Source `prod` memisahkan adapter Supabase dan Firebase. Neon menyimpan registry kolam dan audit log. Mapper membaca pH, suhu, kekeruhan, dan TDS sebagai angka atau null. Untuk data Firebase, timestamp epoch dikonversi berdasarkan besarnya nilai dan string diparse menjadi ISO. Timestamp string tanpa offset bergantung pada zona parser. Unit diasumsikan dari kontrak dan label. Kalibrasi sensor maupun unit di perangkat tidak diperiksa di produksi. |
| Sumber data → BFF | BFF mengambil sampai 100 pembacaan. UI ikut mengirim angka dari kartu yang telah dirender melalui query. Bila berbeda dengan hasil pembacaan terbaru, BFF menambahkan satu row bertimestamp `Date.now()`. Jika tidak ada histori, nilai yang diberikan query juga bisa dibungkus seolah observasi baru. Ini dapat mencampur snapshot berbeda, menutupi staleness dan mengubah slope. Deduplikasi payload menggunakan timestamp ISO. |
| BFF → FastAPI | BFF mengirim `shadow` dan memilih satu `FISCYCLE_WATER_V3_POOL_ID` global, default `catfish_control`, walaupun kolam dashboard dibaca per ID. Histori diambil pada request dan dikirim ke endpoint stateless. Callback `/ingest/sensor` dan pembacaan hasil SQLite tidak digunakan oleh route ini. Header auth hanya dipasang dari server. Timeout 2.500 ms. Kesalahan upstream dan bentuk respons yang ditolak parser berpindah ke fallback. |
| FastAPI → BFF | Shape upstream berisi A 4, B 12 dan C 15. BFF membuang forecast, membuang informasi detail `heuristic_indicator`, dan memakai `latestForParse` untuk angka sensor yang ditampilkan. Parser mereduksi kualitas `INVALID` atau `PARTIAL` ke `INSUFFICIENT` pada tingkat agregat. Jika semua overall kosong, seluruh hasil upstream ditolak, termasuk output A atau B yang bisa tetap sah. |
| BFF → UI | Kartu memilih horizon 30, 60, atau 120 menit dan merender score/risk level yang diterima. Label threshold bisa berasal dari database meski skor dihitung oleh policy FastAPI. Kartu menampilkan mode dan stale, tetapi fallback tetap menghitung risiko dari histori stale. Histori grafik di mapper mengisi nilai sensor yang null menjadi nol, sedangkan nilai null tetap ditangani di jalur payload AI. |

[Adapter sensor prod](https://github.com/fardanhafidz/fiscycle/blob/7579788bf420c4bc2dced4230f518e939e4721d8/lib/server/pools/adapters.ts) · [Registry prod](https://github.com/fardanhafidz/fiscycle/blob/7579788bf420c4bc2dced4230f518e939e4721d8/lib/server/pools/registry.ts) · [Mapping payload dan fallback](https://github.com/fardanhafidz/fiscycle/blob/7579788bf420c4bc2dced4230f518e939e4721d8/app/api/ai/recommend/%5BpondId%5D/route.ts#L65-L163) · [Mapping histori UI](https://github.com/fardanhafidz/fiscycle/blob/7579788bf420c4bc2dced4230f518e939e4721d8/lib/sensorPonds.ts#L8-L24)

## 6. Bug dan rekomendasi

Severity tinggi menandakan dampak langsung pada fungsi inti, atribusi kolam, atau keputusan pengguna. Severity sedang menandakan degradasi visibilitas dan interpretasi yang masih bisa ditelusuri.

| ID | Severity | Bukti | Rekomendasi dan kriteria lulus |
|---|---|---|---|
| WA-01 | Tinggi | Dua kebijakan ambang. Fallback seed 8 NTU dengan margin 25 menghasilkan 76 pada data stabil. Parser dapat memasang label 8 pada skor FastAPI yang memakai 88,8. Terbukti dengan uji TypeScript. | Tetapkan policy efektif per kolam dengan sumber, margin, approval, dan fingerprint. Review angka bersama pemilik domain. Respons dan label UI harus memakai policy fingerprint dan nilai ambang yang dipakai menghitung skor. Uji ulang mode FastAPI dan fallback dengan input identik. |
| WA-02 | Tinggi | Model B hilang dari parser, respons BFF, dan kartu diagnostik. Ditemukan pada source dan uji pemetaan respons aktual. | Lewatkan dan tampilkan seluruh 12 target, termasuk unit, metode, waktu origin/target, fallback, dan status ketersediaan. Uji kontrak 4/12/15 dari upstream ke UI. |
| WA-03 | Tinggi | Mapping upstream memakai pool ID global. Histori kolam berbeda bisa dinilai memakai model dan threshold `catfish_control` jika URL dan token aktif. Confirmed di source, instance produksi belum dapat diuji. | Petakan ID workspace ke ID sensor dan ID model yang eksplisit per kolam. Uji dua kolam dengan policy dan histori berbeda serta penolakan domain yang tidak dikenal. |
| WA-04 | Tinggi | BFF dapat menambahkan snapshot query dengan jam server. Ketika upstream berhenti memberi risiko pada data stale, parser jatuh ke fallback yang tetap memberi 76 pada uji stale. Confirmed lewat source dan fixture. | Pertahankan timestamp observasi asli. Pisahkan input manual/demo dari jalur live. Batasi tampilan skor stale sebagai arsip dengan umur dan alasan yang jelas. Tambahkan regresi untuk perbedaan dua snapshot dan data >600 detik. |
| WA-05 | Sedang | Health publik bridge legacy merespons `ok=true` dan `ready=true` dalam fallback. URL dan readiness Water V3 menggunakan jalur lain. Teramati melalui HTTPS produksi. | Tambahkan diagnostik Water V3 yang mengungkap upstream status, mode, source revision, image digest, artifact digest, policy fingerprint, waktu observasi terakhir, dan umur histori tanpa mengekspos rahasia. |
| WA-06 | Sedang | Parser menghilangkan penjelasan `heuristic_indicator` dan detail ketersediaan upstream. Jenis kualitas agregat `INVALID/PARTIAL` melebur. Policy ID fallback statis walaupun ambang berubah. Confirmed di source. | Pertahankan field diagnostik per target, metode, kontribusi overall, kualitas, reason code dan versi policy aktual dalam log terstruktur. Uji kasus partial, null dan policy mismatch. |
| WA-07 | Sedang | Mapper histori grafik mengganti null dengan 0. Bisa terlihat seperti dropout numerik pada bidang dashboard. Confirmed di source. | Pertahankan null dan tampilkan gap di grafik. Uji grafik dengan satu sensor hilang dan pastikan skala serta unit benar. |
| WA-08 | Sedang | Endpoint AI `latest` membaca hasil tersimpan terbaru tanpa mengklasifikasikan ulang umur pada saat GET. Temuan statis. | Paparkan umur observasi dan kedaluwarsa per horizon pada konsumen endpoint ini. Uji pembacaan ulang setelah pengirim berhenti. |

## 7. Hasil regresi

| Uji | Hasil |
|---|---|
| Python backend | **27 lulus**. Tes validasi sensor, histori dan kausalitas, episode, auth, persistence, fallback artefak, dan storage. Peringatan dependensi tercatat. [Output](reports/deployment-audit/AI_TESTS.txt) |
| TypeScript branch `prod` | **9 lulus**. Satu fixture JSON aktual awalnya tidak ditemukan karena path relatif ke checkout lain. Setelah fixture yang sama ditaruh di layout yang diharapkan pada folder audit, suite yang sama lulus. [Output](reports/deployment-audit/FRONTEND_TESTS.txt) |
| HTTP lokal, 10 kondisi terkendali | **10 lulus**. Stabil memberi kekeruhan 0. Dekat batas memberi 88,16 tanpa pelanggaran aktif. Di atas batas memberi 95 dan pelanggaran aktif. Tren memburuk memberi 70 dengan alasan estimasi crossing. Lonjakan TDS terdeteksi. Histori satu bacaan memakai persistence. Sensor hilang dan sentinel invalid tidak menghasilkan risiko untuk parameter itu. Data stale menahan overall. [Bukti](reports/deployment-audit/LOCAL_SCENARIOS_ACTUAL_HTTP.json) |
| Callback HTTP, worker dan storage | **Lulus**, 42 observasi aktual dari arsip dengan timestamp digeser untuk menguji jalur `live` lokal. Login sensor produksi tidak terlibat. Callback 202, hasil terakhir tersedia, 4/12/15 tersimpan, kirim ulang tidak menduplikasi. [Bukti](reports/deployment-audit/API_CALLBACK_LOOPBACK.json) |
| Replay HTTP dengan evaluasi | **Lulus**, 180 observasi historis dari CSV. Saat verifier memenuhi syarat lulus, 1.321 outcome forecast dan 987 outcome indikator risiko tercatat. Kelima belas target risiko punya outcome, recovery teramati, duplicate idempoten, dan payload konflik ditolak 409. [Bukti](reports/deployment-audit/LOCAL_REPLAY_TEST_RESULT.json) |
| Reproduksi TypeScript dan parser | **Lulus**, kasus 47/0/76 secara terkendali, label threshold mismatch, forecast hilang, fallback pada upstream overall kosong, dan skor stale tetap terhitung pada fallback. [Bukti](reports/deployment-audit/RISK_REPRODUCTION.json) |
| Dashboard produksi dan IoT real-time | **Terhalang akses**, bridge publik terukur, akun telemetry maupun URL origin Water V3 belum tersedia untuk audit. Source `prod` dan probe publik tidak cukup untuk membuktikan alur utuh. |

## 8. Bukti yang diperlukan untuk menutup insiden

1. Ekspor satu jejak dari domain `water_v3_anomaly_risk` di `ai_inference_logs` yang waktunya sesuai kejadian. Sertakan `request_payload`, `response_payload`, `execution_mode`, jam sumber dengan offset, ID kolam, dan horizon. Route produksi berupaya mencatat data ini setelah inferensi. Kegagalan logging tidak menghalangi respons.
2. Dari host Water V3 aktif, rekam `/health`, `/models/status`, revisi source, digest image/bundle, fingerprint policy yang dimuat dan batas/margin per kolam. Sertakan nama variabel dan nilainya hanya bila bukan rahasia. Ambil upstream JSON untuk request insiden jika disimpan di log.
3. Cocokkan ID dan waktu observasi dari sumber IoT dengan payload BFF, response FastAPI, response BFF, dan angka yang dirender. Putar kembali payload dan policy yang sama di lingkungan audit. Bandingkan `heuristic_indicator`, `reason_codes`, `active_violation`, `score_type`, dan kontributor overall sebelum menyimpulkan jalur yang benar-benar memicu kasus.

Belum ada dasar untuk menyatakan Model B tersedia end-to-end pada dashboard produksi. Audit ini menghasilkan bukti dan rekomendasi tanpa retraining, mengganti model, mengedit policy, atau mengubah deployment.
