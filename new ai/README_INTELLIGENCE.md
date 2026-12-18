# Fiscycle AI — Explainable Predictive Water Quality Intelligence

Rilis **3.1.0** menilai perubahan sensor, memprakirakan lintasan kualitas air, dan menunjukkan alasan indikator risiko. Empat parameter yang didukung adalah pH, suhu, kekeruhan, dan TDS. Service memakai model terlatih dan aturan numerik di CPU.

| Model | Keluaran |
|---|---|
| A · Anomali | Status tiap sensor, nilai kini dan sebelumnya, bukti perubahan, kualitas data, dan pemeriksaan yang relevan. |
| B · Forecast | 40 titik per parameter setiap 3 menit hingga +120 menit. Keluaran +30, +60, dan +120 tetap ada dalam kontrak lama. |
| C · Risiko | Skor 0–100, kontribusi komponen, waktu proyeksi keluar ambang, indikator overall, dan cakupan sensor. |

## Jalankan di Windows

Ekstrak ZIP dan jalankan `START_FISCYCLE_AI.cmd` dengan Python 3.13 64-bit. Pemasangan pertama memerlukan akses PyPI. Buka [Swagger lokal](http://127.0.0.1:8003/docs). Gunakan token dari konfigurasi server atau dari `.cache/final-local-secrets.json` untuk akses lokal. Simpan token pada backend.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe tools/launch_final.py --check
.\.venv\Scripts\python.exe tools/launch_final.py
```

## Demo dan handover

[Panduan demo](DEMO_GUIDE.md) · [Respons JSON aktual](reports/intelligence/demo/predict_all_actual.json) · [Grafik historis dan forecast](reports/intelligence/demo/DEMO_FORECAST.png)

[Kontrak API dan dashboard](API_DOCUMENTATION.md) · [Evaluasi model](MODEL_EVALUATION.md) · [Audit teknis](AUDIT_REPORT.md) · [Verifikasi rilis](FINAL_RELEASE_REPORT.md) · [Panduan deployment](DEPLOYMENT_GUIDE.md)

Rilis siap untuk demonstrasi lokal dengan replay berlabel dan integrasi backend. Validasi lapangan lintas kolam, koneksi IoT produksi, dan deployment cloud memerlukan verifikasi di lingkungan tujuan. Ambang yang disertakan berstatus riset. Gunakan skor untuk memprioritaskan pemeriksaan sensor dan kondisi air.
