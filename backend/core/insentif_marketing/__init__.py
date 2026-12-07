"""Insentif & bonus Marketing (keputusan pengguna 7 Des 2026).

Satu modul untuk staf Marketing dan kreator: skema dikonfigurasi (bonus target bertingkat, persen omzet setelah retur,
Rp per pcs), dihitung per bulan Marketing (``core.bulan_marketing``), disetujui pemilik dengan jurnal akrual, lalu
dicairkan Keuangan terpisah dari gaji dengan PPh 21 sesuai setelan.

* ``hitung``    — rumus murni (tanpa database).
* ``kunci``     — entri pcs kreator yang sudah masuk batch disetujui terkunci.
* ``batch``     — hitung draf per bulan Marketing, koreksi, setujui.
* ``jurnal``    — jurnal akrual (profil posting ``marketing_incentive``).
* ``pencairan`` — setelan & ringkasan pencairan, cairkan, batal cair.
* ``pajak``     — PPh 21 insentif (masuk gaji / potong saat cair / di luar ERP).

Konfigurasi insentif KREATOR tetap di data kreator (layar KOL, ``routes/marketing_kol_incentive.py``) — modul ini
membacanya, tidak menyalinnya.
"""
