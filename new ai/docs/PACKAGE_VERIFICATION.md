# Verifikasi paket `new ai`

Paket dijalankan langsung dari `D:\project\Fyscycle\fiscycle-model-ai\new ai` menggunakan `.venv` baru dan Python 3.13.3 pada Windows.

| Pemeriksaan | Hasil |
|---|---|
| Instalasi dependensi terkunci dan `pip check` | Lulus. Tidak ada konflik dependensi. |
| SHA-256 CSV, policy, sumber training dan bundle | Cocok dengan freeze asli. |
| Muat bundle | Dua Isolation Forest, tiga regresi linear, dan sembilan baseline persistence tersedia. |
| Pytest | 6 lulus. Satu peringatan deprecation dari TestClient. |
| HTTP loopback dengan Uvicorn dan token | Lima kelompok pemeriksaan lulus. Semua 12 forecast cocok dengan hasil holdout, skor Model A tersedia, dan 15 target Model C mengembalikan abstain. |
| Ekspor kontrak | Enam endpoint tercatat di `OPENAPI.json`. |
| Build dan run Docker | Belum dijalankan karena Docker Engine tidak tersedia di workspace. |
| Deployment cloud | Belum dijalankan. |

Bukti HTTP tersimpan di `reports/api_smoke.json`. Pemindahan tidak melatih ulang model. Bundle memuat artefak dengan checksum yang sama seperti saat evaluasi data baru selesai. CSV lokal dan prediksi rinci diabaikan Git dan dikecualikan dari konteks Docker.
