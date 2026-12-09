# Retrain 20261209070706-ieee_cis-retrain-lightgbm_no_behavior

Simulated time: day 182. Only matured days were read (longest chargeback delay 30 days, so data up to day 151).

| Window | Days | Rows | Fraud |
|---|---|---:|---:|
| fit (negatives sampled) | 0-121 | 116,279 | 14,785 |
| validation | 122-151 | 85,043 | 2,884 |

Model `lightgbm_no_behavior` (10 trials, 112 s fit), calibration `sigmoid`. Champion it would replace: `20261124083727-ieee_cis-lightgbm_no_behavior`.

Validation (used for selection and thresholds, so optimistic): PR-AUC 0.6197, ROC-AUC 0.9285, Brier 0.01903, policy cost 255,696.
Policy thresholds: REVIEW 0.1590, DECLINE 0.5136; validation rates {"approve": 0.96, "review": 0.0221, "decline": 0.0179}.

MLflow: model `riskstream-ieee_cis` version 1, alias `challenger`.
Bundle: `C:\Users\Kaushik\Desktop\RiskStream\models\challengers\20261209070706-ieee_cis-retrain-lightgbm_no_behavior`. Policy: `C:\Users\Kaushik\Desktop\RiskStream\models\policies\20261209070706-ieee_cis-retrain-lightgbm_no_behavior\policy-ieee-1.1.0-20261209072415.json` (unapproved).

**Not a promotion.** The challenger has been judged only on its own validation window. The original test split was not read. The champion comparison and the promotion rule are Phase 7 part 5. Labels are the dataset's truth for matured payments (simulation).
