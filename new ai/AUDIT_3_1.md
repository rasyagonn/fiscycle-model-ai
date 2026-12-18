# Audit rilis Water AI 3.1.0

## Jejak insiden lama

Audit deployment sebelumnya merekam dashboard produksi dan menelusuri branch `prod` di commit `7579788bf420c4bc2dced4230f518e939e4721d8`. Parser lama membuang Model B dan dapat mengganti label ambang FastAPI dengan nilai dari registry database. Fallback TypeScript mengambil ambang kekeruhan 8 NTU dari seed, sambil mempertahankan margin 25 NTU. Skor stabil muncul dari kedekatan `1 − (8 − 3)/25 = 0,8` yang membobot jumlah 0,95 pada tiga komponen. Hasilnya **76/100**, walau pembacaan 3 NTU masih di bawah ambang.

Eksekusi ulang kode lama dengan fixture terkontrol menghasilkan pH 47,10, suhu 0, kekeruhan 76, dan overall 76. Ini membuktikan mekanisme fallback. Histori asli, mode, horizon dan konfigurasi persis pada kejadian produksi belum diperoleh. Kebijakan FastAPI 3.0 yang ada di ZIP memakai 88,8 NTU, sehingga ambang 8 pada laporan dashboard belum bisa dikaitkan dengan origin produksi dari bukti yang tersedia. [Reproduksi legacy terkontrol](reports/intelligence/LEGACY_INCIDENT_REPRODUCTION.json)

## Perbaikan di rilis ini

- Service mempublikasikan threshold, margin, bobot dan fingerprint yang dipakai. Adaptor dashboard memvalidasi policy dan meneruskan Model B sebagai lintasan penuh. Ambang bawaan empat sensor dipertahankan. Perubahan bobot untuk Model C memberi kontribusi pada flag anomali yang relevan dan durasi pelampauan.
- Policy untuk ambang atas TDS/kekeruhan harus mempunyai margin yang muat dalam rentang nonnegatif. Uji menunjukkan 8 NTU dengan margin 25 NTU ditolak saat validasi policy. Batas 88,8 NTU dan margin 25 NTU pada fixture stabil 3 NTU menghasilkan **0/100**. Batas tersebut tetap berstatus ambang riset.
- Risiko memakai maksimum parameter per horizon dan membaca seluruh titik lintasan sampai horizon terkait. Timestamp crossing pada grid dibedakan dari estimasi ekstrapolasi tren. Komponen skor bisa dijumlahkan kembali, termasuk lantai skor dan pengaruh horizon sebelumnya.
- Forecast dan skor terkini bertanda stale bila input sensor sudah tua. Pembacaan ulang hasil tersimpan memberi `delivery_freshness`. Adaptor menahan hasil stale dari tampilan forecast dan risk yang aktif. Data hilang tetap null.
- Bundle lama dicek dengan checksum, sementara artefak lintasan berdiri sendiri. Ketiga anchor tetap tersedia dan model baru dilayani hanya untuk kolam fit yang sesuai.

## Status open

Repo dashboard dan konfigurasi origin produksi dikelola terpisah. Adaptor dan kontrak sudah diuji terhadap FastAPI lokal. Pemasangan BFF, pemetaan kolam produksi, akses telemetry, dan konfirmasi image serta policy runtime perlu dilakukan di lingkungan yang berwenang. Dokumen audit deployment lengkap sebelumnya tetap tersedia di workspace.
