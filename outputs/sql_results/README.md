# SQL results

Each file is one SQL view from [`sql/02_views.sql`](../../sql/02_views.sql), saved as CSV by `scripts/03_build_database.py`.

GitHub only shows a CSV as a table when it is under about 512 KB. For the four bigger files, open the **preview** (the first 100 rows) to see the table here, or click **View raw** / **Download** on the full file.

| File | Question | What it holds | Rows | Preview |
|---|---|---|---|---|
| [`v_baseline.csv`](v_baseline.csv) | All | The normal level for each chokepoint, vessel type and calendar day, averaged over 2019 and 2022 (2020 and 2021 left out for Covid) | 61,320 | [preview](preview/v_baseline_preview.csv) |
| [`v_pct_vs_baseline.csv`](v_pct_vs_baseline.csv) | Q1 | Daily ships against the baseline, smoothed over 7 and 28 days (all vessel types together) | 81,312 | [preview](preview/v_pct_vs_baseline_preview.csv) |
| [`v_event_window.csv`](v_event_window.csv) | Q1, Q3 | Every day from 60 days before to 180 days after each shock, at each chokepoint it hit or sent traffic to | 7,230 | [preview](preview/v_event_window_preview.csv) |
| [`v_rerouting.csv`](v_rerouting.csv) | Q2 | From the Red Sea start: Suez's daily shortfall next to the Cape of Good Hope's daily surplus, with running totals | 1,095 | (small enough to show) |
| [`v_port_loss_rank.csv`](v_port_loss_rank.csv) | Q4 | Each port's trade tonnes in the event window against the same months of the baseline years, ranked | 1,133 | (small enough to show) |
| [`v_country_loss_rank.csv`](v_country_loss_rank.csv) | Q4 | The same ranking by country | 210 | (small enough to show) |
| [`v_recovery_days.csv`](v_recovery_days.csv) | Q5 | Days each chokepoint took to get back within 10% of normal and stay there for 28 days | 4 | (small enough to show) |
| [`v_chokepoint_monthly.csv`](v_chokepoint_monthly.csv) | Charts | Monthly totals per chokepoint and vessel type | 16,128 | [preview](preview/v_chokepoint_monthly_preview.csv) |

**Reading `v_recovery_days.csv`:** "not recovered" in `recovery_date` and `recovery_days` means the route is still below normal at the end of the data (13 December 2026), so there is no recovery date yet. It is a result, not missing data. In the database view those cells are empty (NULL).

Percent columns (`pct_...`) are percent changes against the baseline, so `-45.0` means 45% below normal.
