# Fiscycle Water V3 Shadow

V3 berada di folder `new ai`. Bundle beku berada di `artifacts/v3.0.0-shadow/`. Service ini menerima bacaan dari backend, menjalankan A/B/C dengan worker, lalu menyimpan prediksi dan menilainya ketika observasi berikutnya tersedia. Port lokal 8003.

## Jalankan demo lokal

Di PowerShell dari folder `new ai`, pastikan Python 3.13 tersedia. Perintah berikut memakai dua token acak untuk sesi terminal. Mereka bisa ditetapkan melalui secret manager ketika service dihosting.

```powershell
$env:FISCYCLE_V3_INGEST_TOKEN = python -c "import secrets; print(secrets.token_urlsafe(32))"
$env:FISCYCLE_V3_RESEARCH_TOKEN = python -c "import secrets; print(secrets.token_urlsafe(32))"
$env:FISCYCLE_V3_REPLAY_INGEST = '1'
$env:FISCYCLE_V3_DB = '.cache/demo-v3.sqlite3'
.\START_V3_WINDOWS.cmd
```

Swagger ada di `http://127.0.0.1:8003/docs`. Gunakan `/health` untuk cek worker dan storage, serta Bearer token melalui tombol **Authorize** untuk route terproteksi. Untuk replay, gunakan terminal yang mewarisi token riset yang sama. Jika terminal terpisah, tetapkan token yang sama lewat secret store atau jalankan dua proses dari shell induk yang sama.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-research.txt
.\.venv\Scripts\python.exe tools/replay_water_v3.py --since '2026-12-06T08:15:00Z' --rows 125
```

Tool ini membaca CSV asli, POST satu per satu, menunggu worker dan outcome matang, lalu menyimpan hasil. Jalankan pada database demo terpisah untuk setiap run yang ingin dibandingkan. `GET /monitoring/performance?pool_id=catfish_control&lane=replay&days=1` mengembalikan evaluasi yang sudah tersedia.

## Hubungkan database sensor yang sudah ada

Checkout frontend yang dapat diperiksa mempunyai route `app/api/iot/telemetry` yang memperbarui `SEED_PONDS` di memori. Tidak ditemukan skema database produksi atau change feed yang dapat diuji. Database sensor yang sebenarnya tetap sumber utama. Penyimpanan V3 berfungsi sebagai inbox, histori kausal, ledger prediksi, dan registry AI.

Pilihan yang disarankan adalah **callback dari backend sesudah commit**. Backend menyimpan bacaan dan event outbox secara atomik, kemudian mengirim event ke `POST /ingest/sensor`. Ulangi 5xx dengan backoff. Respons 202 berarti event tersimpan untuk diproses, termasuk ketika `duplicate=true`. Konflik timestamp/ID dengan payload berbeda menghasilkan 409 dan perlu review data. Gunakan ID row asli yang stabil per pond dan waktu pengukuran ISO ber-offset. Worker mencatat waktu terima server sendiri dan membatasi histori pada bacaan yang sudah tersedia saat prediksi dibuat. Event terlambat tersimpan sebagai `late`, sehingga bisa ikut histori berikutnya tanpa menulis ulang prediksi sebelumnya.

Kontrak callback:

```json
{
  "pool_id": "ID_KOLAM_YANG_DIOTORISASI",
  "sensor_record_id": "ID_ROW_SENSOR",
  "reading": {
    "created_at": "2026-12-14T07:00:00Z",
    "ph": null,
    "temperature": null,
    "turbidity": null,
    "tds": null
  }
}
```

Isi `reading` dari row database yang baru disimpan. `null` berarti pengukuran tidak tersedia. Unit utama **pH, °C, NTU, ppm**. Kolom opsional untuk diagnostik mengikuti OpenAPI. `catfish_control` adalah domain bundle saat ini. Pond tambahan dapat diizinkan untuk QA dan routing, tetapi prediksi learned menahan keluaran untuk pond yang belum dilatih.

Jika callback belum tersedia, V3 bisa membaca feed HTTP yang ditetapkan dengan `FISCYCLE_V3_SENSOR_FEED_URL` dan `FISCYCLE_V3_SENSOR_FEED_TOKEN`. Endpoint backend menerima `GET ?cursor=...&limit=100` dan mengembalikan `{ "items": [ ...SensorNotice ], "next_cursor": "..." }`. Feed harus punya urutan stabil menurut event commit dan cursor yang bisa dipakai ulang setelah restart. Worker menyimpan cursor setelah seluruh item tersimpan, dan mencoba lagi saat upstream gagal. Gunakan HTTPS. Dukungan HTTP dibatasi pada loopback untuk uji adapter. V3 tidak membutuhkan kredensial SQL produksi jika memakai jalur ini.

Informasi yang tim backend perlu petakan adalah nama tabel/collection sumber, ID row, ID pond, waktu pengukuran dan commit, empat sensor utama, serta mekanisme durable callback atau cursor. Akses produksi dan verifikasi sesi konektor tetap menunggu informasi tersebut.

## API dan mode

| Endpoint | Peran dan fungsi |
|---|---|
| `GET /health` | Status DB, worker, feed dan versi. |
| `GET /models/status` | 12 target forecast, 15 target risiko dan readiness. |
| `POST /predict/anomaly`, `/predict/forecast`, `/predict/risk`, `/predict/all` | Inferensi stateless dari histori yang diberikan klien. `historical_replay`, `shadow`/`realtime`, dan `operational`. |
| `POST /ingest/sensor` | Antrekan observasi baru dengan token ingest. Replay memakai token riset dan konfigurasi replay aktif. |
| `GET /predictions/latest/{pool_id}`, `/predictions/history/{pool_id}` | Baca hasil persisten. `lane=live` default, `lane=replay` terisolasi. |
| `GET /events/anomalies/{pool_id}` | Episode terkonfirmasi dan status pulih. |
| `GET /monitoring/performance`, `/monitoring/drift` | Operasi, distribusi dan evaluasi untuk pond yang diizinkan. Monitoring `days=1/7/30`. |
| `GET /models/versions`, `/retraining/status` | Registry dan kebijakan retraining. |

Kontrak JSON kompatibel dengan envelope V2.1 pada `/predict/*`. Kolom waktu dan kualitas ditambah. `operational` menjaga probabilitas dan notifikasi risiko nonaktif karena kebijakan belum disahkan. `shadow` menyimpan skor riset. Pembaca dengan token ingest menerima keluaran yang telah membuang skor riset. `historical_replay` memakai waktu observasi sebagai jam simulasi. `schema.sql` secara aditif menyiapkan tabel V3. Lihat [OpenAPI V3](OPENAPI_V3.json).

## Deployment portabel

```powershell
Copy-Item env.v3.example .env.v3
# Isi token yang kuat dan berbeda pada .env.v3 atau inject lewat secret platform.
docker build -f Dockerfile.v3 -t fiscycle-water-v3:shadow .
docker volume create fiscycle-water-v3-state
docker run --rm --env-file .env.v3 -p 127.0.0.1:8003:8003 -v fiscycle-water-v3-state:/var/lib/fiscycle fiscycle-water-v3:shadow
```

Mulai uji kapasitas dengan satu replika/worker, 2 vCPU dan 2 GiB RAM. Simpan SQLite pada volume lokal persisten yang dapat ditulis UID 10001. Untuk rollback runtime, pertahankan semua path model yang terdaftar dan mount artifact eksternal read-only bila dipilih. Konfigurasi ini single-host. Scale-out memerlukan backend ledger transaksional bersama dan uji worker lease sebelum multi-replica. Proses inference dan evaluasi berjalan bersama service, sehingga jangan scale-to-zero jika mengandalkan polling atau pekerjaan yang jatuh tempo. Terapkan HTTPS, allowlist jaringan, dan rate limit gateway. Backup terjadwal harus memakai SQLite backup API atau snapshot dengan service berhenti, sementara data mentah, laporan, dan secret lokal dikecualikan dari image. [Dokumentasi SQLite](https://sqlite.org/wal.html)

## Retraining dan rollback

Jadwalkan monitoring harian dan `tools/manage_water_v3.py assess` melalui scheduler tim, misalnya mingguan. Assessment membaca pertambahan observasi live, evaluasi matang dan skill. Data replay tidak dihitung. Rekomendasi tidak mengubah champion. `export-live` mengekspor hasil sensor live yang tersedia hingga waktu cutoff yang diminta tanpa mengubah sumber.

```powershell
.\.venv\Scripts\python.exe tools/manage_water_v3.py assess
.\.venv\Scripts\python.exe tools/manage_water_v3.py export-live --pond catfish_control --after '2026-12-11T15:00Z' --until '2027-01-15T00:00Z' --out .cache/eligible-live.csv
.\.venv\Scripts\python.exe tools/train_water_v3.py --new-csv .cache/eligible-live.csv --output artifacts/v3-challenger-01
.\.venv\Scripts\python.exe tools/manage_water_v3.py register artifacts/v3-challenger-01
.\.venv\Scripts\python.exe tools/manage_water_v3.py compare --champion artifacts/v3.0.0-shadow --challenger artifacts/v3-challenger-01 --csv .cache/untouched-prospective.csv --out .cache/challenger-review
```

Contoh tanggal ekspor adalah batas input, bukan data live yang sudah tersedia. Default butuh 1.000 observasi baru, tanpa overlap. Blok awal data baru masuk train; selection, calibration dan evaluasi dibuat kronologis terpisah. File prospektif harus sesudah seluruh data kedua bundle. Untuk promosi shadow, review bukti prospektif dari kedua hash, 12 target dengan cukup pasangan, skill makro positif, uji API/integrasi, interval dan kalibrasi. Isi catatan persetujuan bernama setelah review lalu jalankan CLI `promote <digest> --evidence <file> --reviewer <nama>` dan restart. `rollback <digest> --reviewer <nama>` hanya menerima champion terdahulu yang terdaftar. `review-event` menyimpan hasil peninjauan manusia pada episode. Semua operasi ini offline dari sisi HTTP publik.

Hasil ilmiah dan pengujian ada di [laporan final V3](FINAL_V3_REPORT.md).
