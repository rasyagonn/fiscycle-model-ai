# Matriks uji fungsional final

Data historis asli. PASS menunjukkan nilai terhitung melalui HTTP untuk request uji.

| Model A | Implementasi | Hasil | Status |
|---|---|---|---|
| ph | parameter_sensor_rules_and_context | normal | PASS |
| temperature | parameter_sensor_rules_and_context | normal | PASS |
| turbidity | parameter_sensor_rules_and_context | normal | PASS |
| tds | parameter_sensor_rules_and_context | normal | PASS |

| Model B | Menit | Metode | Fallback tersedia | Aktual API | Readiness | Status |
|---|---:|---|---|---:|---|---|
| ph | 30 | hist_residual | Persistence | 6.6167 pH | experimental | PASS |
| ph | 60 | persistence | Persistence | 6.6600 pH | baseline_only | PASS |
| ph | 120 | persistence | Persistence | 6.6600 pH | baseline_only | PASS |
| temperature | 30 | hist_residual | Persistence | 29.7002 °C | experimental | PASS |
| temperature | 60 | hist_residual | Persistence | 29.6562 °C | experimental | PASS |
| temperature | 120 | hist_residual | Persistence | 29.6103 °C | experimental | PASS |
| turbidity | 30 | median | Persistence | 9.5800 NTU | baseline_only | PASS |
| turbidity | 60 | median | Persistence | 9.5800 NTU | baseline_only | PASS |
| turbidity | 120 | median | Persistence | 9.5800 NTU | baseline_only | PASS |
| tds | 30 | persistence | Persistence | 335.0000 ppm | baseline_only | PASS |
| tds | 60 | persistence | Persistence | 335.0000 ppm | baseline_only | PASS |
| tds | 120 | hist_residual | Persistence | 336.8124 ppm | experimental | PASS |

| Model C | Menit | Metode | Skor | Tipe | Probabilitas | Readiness | Status |
|---|---:|---|---:|---|---|---|---|
| ph | 30 | forecast_trend_proximity | 62.14 | heuristic | null | experimental | PASS |
| ph | 60 | forecast_trend_proximity | 62.34 | heuristic | null | experimental | PASS |
| ph | 120 | random_forest | 78.50 | raw_classifier_score | null | experimental | PASS |
| temperature | 30 | random_forest | 5.08 | raw_classifier_score | null | experimental | PASS |
| temperature | 60 | random_forest | 19.78 | raw_classifier_score | null | experimental | PASS |
| temperature | 120 | random_forest | 15.14 | raw_classifier_score | null | experimental | PASS |
| turbidity | 30 | forecast_trend_proximity | 0.00 | heuristic | null | experimental | PASS |
| turbidity | 60 | forecast_trend_proximity | 0.00 | heuristic | null | experimental | PASS |
| turbidity | 120 | forecast_trend_proximity | 0.00 | heuristic | null | experimental | PASS |
| tds | 30 | forecast_trend_proximity | 0.00 | heuristic | null | experimental | PASS |
| tds | 60 | forecast_trend_proximity | 0.00 | heuristic | null | experimental | PASS |
| tds | 120 | forecast_trend_proximity | 0.00 | heuristic | null | experimental | PASS |
| overall | 30 | max_parameter_heuristic | 79.20 | heuristic | null | experimental | PASS |
| overall | 60 | max_parameter_heuristic | 79.20 | heuristic | null | experimental | PASS |
| overall | 120 | max_parameter_heuristic | 79.20 | heuristic | null | experimental | PASS |
