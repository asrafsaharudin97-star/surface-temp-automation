# Surface Temperature Test Automation (v3.29)

Sistem automasi ujian suhu permukaan (*surface temperature test*) untuk PC makmal Windows **tanpa Microsoft Excel**, lengkap dengan kawalan GPIB/LAN, perlindungan keselamatan mandatori, dan penjanaan laporan `.csv`, `.png`, serta `.txt`.

## Ciri Utama (v3.29)
- **Perkakasan Disokong:**
  - **Chamber (Opsyenal):** ESPEC SH-242 (GPIB) — suhu *setpoint* & tempoh *soak* boleh laras bebas; pemasa *soak* hanya bermula apabila suhu masuk julat `Setpoint ± 2.0 °C`.
  - **PSU:** Keysight E3633A / E3648A (GPIB, `OUT1`/`OUT2`, OVP/OCP).
  - **Datalogger:** Yokogawa GP10 / GP20 / DX220 via LAN (`192.168.0.10`, port lalai **`34318`**) dengan **Auto-Sense Channel** (saluran aktif pertama = Ambient, selebihnya = UUT).
  - **Power Meter (Opsyenal):** Yokogawa siri WT (`WT310E`, `WT310`, `WT210`, `WT500`) via GPIB.
- **Kawalan Kuasa & Urutan Ujian:**
  - Rekod `T_amb,init` -> Chamber Soak -> **Sense Pulse (`1.0 V` / `3.0 s`)** ukur `R_initial` -> Kuasa Utama ON (`5 s` Grace Period).
  - Logik **CV** & **CP** diasingkan (*Single-Stage* lalai, *Multi-Step* opsyenal). Mod CP menggunakan `V_start = sqrt(P_target * R_initial)` (*soft-start* 90%) dan **Pilihan A** untuk had tepu (*compliance*): kekal pada had OVP/OCP, rekod amaran, teruskan hingga tamat normal.
  - *Sampling* 10 saat (`3x retry`), syarat stabil `<= ±1.0 °C/jam` selama 1 jam penuh, *Max Timeout* 3 jam/fasa, rekod `R_final` & `Delta R%` sebelum `OUTP OFF`.
- **Keselamatan Mandatori (Aktif 100% di Latar Belakang):**
  - **Component Burn** & **TC Open/Burn:** Auto-Abort (`OUTP OFF`), penggera audio/visual, simpan laporan bukti.
  - **TC Detached:** Auto-PAUSE (PSU kekal ON) + penggera audio & *pop-up* supaya **Tester** lekatkan semula TC & tekan `RESUME`.
  - **Failsafe Sistem:** Sekatan tutup tetingkap (`X`) semasa ujian aktif, `atexit` `OUTP OFF`, dan Windows *Keep-Awake* (`SetThreadExecutionState`).
- **Laporan Tanpa Excel:**
  - Nama fail: `YYYYMMDD_HHMMSS_<SampleID>.csv / .png / .txt` (lengkap dengan metadata `Sample ID`, `Tester`, `Notes` — tanpa label Pass/Fail).

## Cara Jalankan (Python)
```bash
pip install -r requirements.txt
python main.py
```

## Cara Jalankan Ujian Integrasi & Stress Test 12 Jam
```bash
python -m unittest discover -s tests -v
```

## Cara Bina `.exe` Standalone (`--noconsole`)
Klik dua kali **`build_exe.bat`** di PC Windows, atau jalankan:
```bash
pyinstaller --clean surface_temp_automation.spec
```
Fail `.exe` akan dijana di `dist\SurfaceTempAutomation_v3.29.exe`.
