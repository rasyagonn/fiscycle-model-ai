# Deployment Water AI 3.1.0

## Konfigurasi

Gunakan paket handover di root folder hasil ekstrak. Salin `env.example` sebagai `.env` dan isi bearer ingest dan research dengan nilai berbeda. Simpan token research hanya untuk operator yang memerlukan replay. Untuk produksi, set `FISCYCLE_V3_REPLAY_INGEST=0`, pilih `FISCYCLE_V3_ALLOWED_POOLS` berdasarkan mapping resmi, dan isi `FISCYCLE_FINAL_POLICY` bila memakai file di luar bundle. Mount kebijakan baca-saja. Gunakan policy yang sudah ditinjau, termasuk sumber, unit, ambang, dan margin.

```powershell
Copy-Item env.example .env
docker build -t fiscycle-ai:3.1.0 .
docker volume create fiscycle-ai-state
docker run --rm --env-file .env -p 127.0.0.1:8003:8003 -v fiscycle-ai-state:/var/lib/fiscycle fiscycle-ai:3.1.0
```

Di workspace sumber gunakan `docker build -f Dockerfile.v3 -t fiscycle-ai:3.1.0 .`. Container menjalankan satu worker untuk SQLite. Port internal 8003, storage yang bisa ditulis UID 10001, volume persisten, HTTPS dari gateway, dan backup SQLite. Artefak lama dan lintasan diload saat startup. Gunakan HTTP health check dan verifikasi digest kedua artefak sebelum mengarahkan trafik.

## Urutan staging dan cutover

1. Jalankan `tools/verify_intelligence.py --output .cache/staging-verification` di environment lokal bersih. Skrip membuat service di loopback serta SQLite uji, dan mengirim ulang 180 pembacaan historis tanpa menyentuh database produksi.
2. Deploy image ke instance staging dan verifikasi `/health`, `/models/status`, policy fingerprint, pool mapping, dan 4/12/160/15 keluaran. Lakukan auth check, fresh/missing sensor, dan verifikasi callback idempoten.
3. Hubungkan backend ke `POST /ingest/sensor` setelah insert sumber. Untuk feed pull opsional gunakan `FISCYCLE_V3_SENSOR_FEED_URL` dan token server dari change feed yang berizin. Tampilkan hasil dari endpoint latest setelah memeriksa `delivery_freshness`.
4. Terapkan mapping dashboard untuk satu kolam staging. Bandingkan waktu dan pool dari source ke hasil di UI. Render threshold dari policy efektif. Verifikasi cepat bahwa UI memperlihatkan data tidak tersedia ketika upstream berhenti.
5. Catat digest image, checksum bundle, policy fingerprint dan Vercel commit yang dilayani, lalu pindahkan endpoint BFF. Simpan konfigurasi sebelumnya untuk rollback dan backup database.

Pemeriksaan Azure baca-saja menemukan resource group `rg-fiscycle-ai`, managed environment `fiscycle-ai-env`, registry `ca9edb09a3d8acr`, dan identity `fiscycle-runtime-pull`. Tidak ada Container App di resource group itu saat diverifikasi. Untuk memakai target tersebut, pemilik deployment perlu menetapkan nama aplikasi staging, akses ingress, identitas pull registry, dan storage persisten. Image dapat dibangun dari konteks runtime bersih melalui runner Docker atau ACR Tasks yang sudah diotorisasi.

Docker tidak terpasang di mesin verifikasi ini. Image, cloud staging, kredensial dan alur IoT produksi belum diuji pada target. Jangan arahkan browser langsung ke origin dengan token ingest.
