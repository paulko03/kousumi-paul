# Aeron Systems Weather Network Audit — Kousumi Paul
Repository: https://github.com/paulko03/kousumi-paul
Walkthrough Video (~3 min): https://drive.google.com/file/d/1TsKSSeIYjoC0AZ97no6iZHulHDH1pEca/view?usp=drive_link
CLI Usage: `python3 check_network.py <path_to_data_pack>`

## Overview
Automated quality-audit script (`check_network.py`), anomaly flags (`flags.csv`), printable coordinator report (`report.html`), engineering rationale (`DECISIONS.md`), and AI session logs (`ai_logs/`) for the Aeron Systems weather station pack (`S01`–`S08`).

## Repository Contents
* `check_network.py` — Reads a data pack directory (`stations.csv`, `S01.csv`–`S08.csv`, `S01.nmea`–`S08.nmea`) and writes `flags.csv`.
* `flags.csv` — Timestamped station/channel anomalies with recommended actions (`exclude`, `correct`, `keep`) and notes.
* `report.html` — A4-printable summary report for the network coordinator, including field notes such as the `S07` technician visit.
* `DECISIONS.md` — Key flagging/correction rationales and hand calculation of solar noon at `S04` on 20 March 2025.
* `ai_logs/` — Logs/transcripts of AI assistance used during development.

## How to Run
1. Place the weather data pack files in a working directory (such as `/tmp/data_pack`) rather than committing raw data files to the repository.
2. Run `python3 check_network.py /tmp/data_pack`.
3. Inspect the generated `flags.csv` and open `report.html` in a browser to print/save as A4 PDF if needed.